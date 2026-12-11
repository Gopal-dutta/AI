"""report.py — AKG AI ClaimBrain v12.1
- DOCX: python-docx (replaces Node.js — no npm dependency)
- PDF: tight column widths, no KeepTogether overflow, nested tables fit columns
- Download: StreamingResponse with Content-Disposition: attachment
- Section 7 always before 8
- Regarding line: uses cause_of_loss not insured (fixes "11,11..." in subject)
"""
from __future__ import annotations
import json, logging, os, re, threading, time, uuid
from datetime import datetime
from contextvars import ContextVar
from functools import wraps
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from backend.env_loader import load_project_env
from backend.db.report_jobs_db import (
    cleanup_report_jobs, get_report_job as _db_get_report_job,
    list_report_jobs_by_session, set_report_job, update_report_job)
from backend.rag.query_engine import extract_report_fields, extract_report_fields_with_provenance, query_documents
# Canonical report text - ONE money formatter, ONE list model, ONE English
# backstop, shared by both renderers (see backend/rag/report_text.py).
from backend.rag.report_text import (
    fmt_money, money_in_text, normalize_list_text, is_list_text,
    to_english_text, parse_list, BULLET, SUB_BULLET, canonical_party,
    strip_extraction_language, MD_UNDERSCORE_RE, space_number_units,
    collapse_source_soft_wraps, smart_title, style_prose, is_shouting, deshout_segments,
    strip_heading_for, strip_section_heading, clean_address, is_cause_phrase, cause_core,
    CLIENT_DOC_LABELS, english_split, has_non_english,
)

load_project_env()
router = APIRouter()
log = logging.getLogger(__name__)
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _workspace_report_path(session_id: str, report_type: str) -> str:
    """Path to the per-workspace, per-report-type saved JSON.

    Layout:  {UPLOAD_DIR}/{sanitized-case}/reports/{FSR|ILA}.json
    e.g. case 'AKG/DL/26-27/00449' + FSR →
         storage/uploads/AKG_DL_26-27_00449/reports/FSR.json

    There is ONE file per report type per case. Generating/downloading the
    same type again OVERWRITES (updates) this same file — never a new one.
    """
    from backend.rag.ingestion import sanitize_id
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(PROJECT_ROOT, base)
    rt = (report_type or "ILA").upper()
    rt = "FSR" if rt == "FSR" else "ILA"
    d = os.path.join(base, sanitize_id(session_id), "reports")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{rt}.json")


def _save_workspace_report(req: "ReportRequest", report: Dict[str, Any],
                           fields: Dict[str, Any], prov: Dict[str, Any]) -> str:
    from backend.rag.atomic_state import state_lock
    with state_lock(_workspace_report_path(req.session_id, req.report_type)):
        return _save_workspace_report_locked(req, report, fields, prov)


def _save_workspace_report_locked(req: "ReportRequest", report: Dict[str, Any],
                                  fields: Dict[str, Any], prov: Dict[str, Any]) -> str:
    """Persist the full editable report state for this case + report type.

    Called on EVERY generate / pdf / docx so that:
      • the first download of the AI-generated report writes the file, and
      • any later 'regenerate' after the user edits fields in the browser
        UPDATES the SAME file (FSR.json or ILA.json) in place.

    Stores everything needed to rebuild the report exactly: the resolved
    fields (incl. the user's manual edits), provenance, observations, all
    UI overrides, and the rendered report dict.
    """
    try:
        path = _workspace_report_path(req.session_id, req.report_type)
        # Preserve the original creation timestamp across updates.
        created_at = datetime.now().isoformat()
        revision = 1
        history: List[Dict[str, Any]] = []
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    _prev = json.load(f) or {}
                created_at = _prev.get("created_at", created_at)
                revision = int(_prev.get("revision", 0)) + 1
                # every earlier revision stays traceable: its immutable snapshot
                # (generated_reports/report_<case>_<ts>.json) is what both renderers take
                history = [h for h in (_prev.get("history") or []) if isinstance(h, dict)]
                if _prev.get("snapshot"):
                    _pf = _prev.get("fields") or {}
                    history.append({"revision": _prev.get("revision"), "snapshot": _prev.get("snapshot"),
                                    "updated_at": _prev.get("updated_at"),
                                    "source_revision": str(_pf.get("source_revision") or "")[:16],
                                    "narrative_asset": str(_pf.get(NARRATIVE_ASSET_KEY) or "")})
            except Exception:
                pass
        payload = {
            "case": req.session_id,
            "report_type": (req.report_type or "ILA").upper(),
            "department": req.department,
            "sub_type": req.sub_type,
            "created_at": created_at,
            "updated_at": datetime.now().isoformat(),
            # P12: which revision this is, and the immutable
            # report_<case>_<ts>.json snapshot it was rendered from.
            "revision": revision,
            "snapshot": report.get("snapshot", ""),
            "history": history,
            # The editable state — fields hold the user's manual edits too.
            "fields": fields,
            "field_provenance": prov,
            "detailed_observations": report.get("observations", {}),
            # UI overrides so the exact same layout regenerates.
            "custom_fields": report.get("custom_fields", {}),
            "custom_sections": report.get("custom_sections", []),
            "hidden_sections": report.get("hidden_sections", []),
            "deleted_fields": req.deleted_fields or {},
            "header_overrides": report.get("header_overrides", {}),
            "photo_paths": report.get("photo_paths", []),
            # Full rendered report (sections, raw_fields, observations).
            "report": report,
        }
        from backend.rag.atomic_state import write_json
        write_json(path, payload)
        log.info("Workspace report saved: %s", path)
        return path
    except Exception as e:
        log.warning("Workspace report save failed: %s", e)
        return ""


# ── Narrative ownership ──────────────────────────────────────────────────────
# COMMON narrative (preamble, About the Insured, project description, the page-1
# brief, the affected-items specification) is generated ONCE for the case by the
# prefetch and reused by both report types — it is handled by the prefetch and
# the field cache, not here.
#
# The occurrence family below belongs to ONE report type and is NEVER shared:
# an ILA's "Occurrence of Loss & Observation" and an FSR's four sections are
# deliberately different documents written from the same evidence.
_FSR_NARRATIVE_KEYS = (
    "incident_in_brief", "cause_of_loss",
    "nature_extent_of_damage", "observation_and_findings", "our_observations",
)
_ILA_NARRATIVE_KEYS = ("ila_occurrence",)
# Back-compat: some callers/tests still import this name.
_NARRATIVE_KEYS = _FSR_NARRATIVE_KEYS
# The Fire ILA's report-type narrative (repo_narrative FIRE_NARRATIVE_KEYS).
_FIRE_ILA_NARRATIVE_KEYS = ("fire_circumstances", "fire_eyewitness",
                            "fire_nature_extent", "fire_observations",
                            "fire_pp_cause", "fire_semantic",
                            # the statement RECORD behind fire_eyewitness: source,
                            # pages, speaker, language, original transcription
                            "fire_statement",
                            # CONSTRUCTION and NEWSPAPER CUTTING / POLICE REPORT (fire_sections):
                            # each section's prose and the record of the located facts it was
                            # written from. An asset written before them simply lacks them.
                            "fire_construction", "fire_newspaper_police_report",
                            "fire_construction_facts", "fire_newspaper_police_facts")


def _is_fire_ila(department: str, report_type: str) -> bool:
    """Department Fire, report type ILA: the Fire ILA profile."""
    return (str(department or "").strip().lower() == "fire"
            and str(report_type or "ILA").upper() != "FSR")


def _is_fire_fsr(department: str, report_type: str) -> bool:
    """Department Fire, report type FSR: the Bajaj General Fire FSR profile (fire_fsr) -- the one
    Fire FSR format; its sub-type names the template (report_schema)."""
    from backend.rag.fire_fsr import is_fire_fsr
    return is_fire_fsr(department, report_type)


def _fire_dept(department: str) -> bool:
    """Either Fire report: the Fire department's evidence rules (read-time evidence, the API
    display precedence, the Fire formatting) apply to both."""
    return str(department or "").strip().lower() == "fire"


def _narrative_keys(report_type: str, department: str = ""):
    """The occurrence family that belongs to THIS report (type + department)."""
    if _is_fire_ila(department, report_type):
        return _FIRE_ILA_NARRATIVE_KEYS
    if _is_fire_fsr(department, report_type):
        from backend.rag.fire_fsr import NARRATIVE_KEYS as _bfsr_keys
        return _bfsr_keys
    return (_FSR_NARRATIVE_KEYS if str(report_type or "ILA").upper() == "FSR"
            else _ILA_NARRATIVE_KEYS)


# ── The narrative asset's COMPLETION marker ─────────────────────────────────
# Written WITH the report-type narrative when it is generated, read back with
# it. Its presence -- not "every key non-blank" -- is what says the asset exists:
# a Fire case with no eyewitness statement legitimately leaves fire_eyewitness
# blank, and "regenerate while any key is blank" then paid for a new narrative
# on every read. A plain key (the field cache drops "_" keys), listed in
# field_cache.REPORT_SPECIFIC_FIELDS, so it is never served to the other type.
NARRATIVE_ASSET_KEY = "narrative_asset"
# A generation the provider did not complete leaves THIS record beside the case's asset,
# never a completion marker: the read names it (narrative_reason GENERATION_FAILED).
GENERATION_FAILED_KEY = "_generation_failed"
# A report profile whose narrative RULES changed: an asset written before carries
# no (or an older) marker and is not reused -- the next EXPLICIT generation writes
# a new one. A profile not listed reuses any saved asset, as before.
#   fire-n2  2026-10-06: fail-closed cause / origin / time / statement-author /
#            count rules and the cause guard (repo_narrative.fire_cause_guard)
#   fire-n3  2026-10-07: the statement is the COMPLETE transcription / English
#            translation (fire_statement record), never a summary; observations
#            are no longer cut at 7
#   fire-n4  2026-10-07: peril-neutral wording (the department is not the peril),
#            typed event times, no negative / document-status / physical-condition /
#            total the documents do not record; the evidence guard
#            (narrative_guard) and the statement fidelity gate on every read
#   fire-n5  2026-10-08: one claim one source, weather / floor / storage facts need
#            a record, verified statement facts only ATTRIBUTED with their meaning
#            locked, never copied outside the quote; observations are findings,
#            never an item inventory (the affected-items table carries that)
#   fire-n7  2026-10-12: the generation-time guard no longer cuts a sentence after
#            'No.' / 'Ltd.', reads a fact inside an OCR paragraph that also holds an
#            address, keeps "were not provided", drops a sentence left dangling,
#            reconciles identifiers / event dates / scanned amounts, and records
#            its removals with the asset (an n6 asset holds sentences cut by the old
#            rules: it is regenerated on the next EXPLICIT request, never on a read)
#   fire-n8  2026-10-22: consolidated section responsibilities, fact-level inspection
#            status and survey-form statement exclusion; the narrative is organised
#            around facts, never documents (no routine document narration or
#            document-by-document comparison, no repetition across sections), and
#            observations follow the 5-7 (up to 10) guide. Old assets are retained;
#            new provider work still requires an explicit preparation request.
#   bfsr-n1  2026-11-02: the Bajaj General Fire FSR (fire_fsr) -- the Fire sections written by the
#            FSR prompts (an attributed statement summary inside Circumstances, the visit-wise damage
#            position inside Nature & Extent), Nature of Business, Water level (located evidence)
#   bfsr-n2  2026-11-03: plain-English Circumstances opening with the recorded water height; a water
#            reading grounded on its own value (its date / place may stand elsewhere in the record);
#            no model-written Cause of Loss (the template's standard sentence)
_NARRATIVE_ASSET_VERSION = {"fire_ila": "fire-n8", "fire_fsr": "bfsr-n2"}


def _narrative_profile(report_type: str, department: str = "") -> str:
    return ("fire_ila" if _is_fire_ila(department, report_type)
            else "fire_fsr" if _is_fire_fsr(department, report_type)
            else str(report_type or "ILA").strip().lower())


def narrative_marker(report_type: str, department: str = "") -> str:
    """'<rules version>:<REPORT TYPE>' -- the completion marker of a new asset."""
    return "%s:%s" % (_NARRATIVE_ASSET_VERSION.get(_narrative_profile(report_type, department))
                      or "n1", str(report_type or "ILA").strip().upper())


def _marker_ok(marker, report_type: str, department: str = "") -> bool:
    """Whether an asset carrying `marker` may be reused for this report profile."""
    need = _NARRATIVE_ASSET_VERSION.get(_narrative_profile(report_type, department))
    if not need:
        return True
    return str(marker or "").split(":")[0] == need


def _prose_of(keys) -> List[str]:
    """The model-written prose sections among `keys` (narrative_guard.MODEL_PROSE_KEYS)."""
    from backend.rag.narrative_guard import MODEL_PROSE_KEYS
    return [k for k in keys if k in MODEL_PROSE_KEYS]


def _finished(vals: Dict[str, Any], keys) -> bool:
    """A marked asset with usable prose; Fire ILA requires every core section.

    Optional sections may legitimately have no source evidence.
    """
    prose = _prose_of(keys)
    if "fire_pp_cause" in keys:
        from backend.rag.fire_narrative_completeness import unusable
        required = {"fire_circumstances", "fire_nature_extent", "fire_observations", "fire_pp_cause"}.intersection(keys)
        if vals.get(GENERATION_FAILED_KEY) or any(unusable(vals.get(k)) for k in required):
            return False
        if "fire_semantic" in keys:
            try:
                if not isinstance(json.loads(vals.get("fire_semantic") or "null"), dict):
                    return False
            except (TypeError, ValueError):
                return False
    return bool(str(vals.get(NARRATIVE_ASSET_KEY) or "").strip()) and (
        not prose or any(str(vals.get(k) or "").strip() for k in prose))


def _generation_failure(session_id: str, report_type: str) -> Optional[Dict[str, Any]]:
    """The failure record beside the case's asset, or None (a read)."""
    try:
        with open(_narrative_asset_path(session_id, report_type), encoding="utf-8") as f:
            rec = (json.load(f) or {}).get(GENERATION_FAILED_KEY)
        return rec if isinstance(rec, dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def _record_generation_failure(session_id: str, report_type: str, fields: Dict[str, Any],
                               failed: List[str], reasons: Optional[Dict[str, str]] = None) -> None:
    """A generation the provider did not complete: one tagged surveyor note, and a record
    beside the case's asset -- never a completion marker; a saved copy's sections are left
    exactly as they were -- so every read can say why the narrative is missing."""
    _kinds = sorted({str(r).split(":")[0] for r in (reasons or {}).values() if r})
    fields["_coverage_notes"] = _replace_notes(fields.get("_coverage_notes"), ("NARRATIVE_GENERATION_FAILED",), [
        "NARRATIVE_GENERATION_FAILED: %d narrative section(s) were not completed (%s)%s - nothing "
        "was saved as finished - prepare the narrative again once the cause is resolved"
        % (len(failed), ", ".join(failed), " - cause: %s" % ", ".join(_kinds) if _kinds else "")])
    path = _narrative_asset_path(session_id, report_type)
    try:
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            doc = {}
        doc = doc if isinstance(doc, dict) else {}
        doc[GENERATION_FAILED_KEY] = {"sections": list(failed), "at": datetime.now().isoformat(timespec="seconds"),
                                      "reasons": dict(reasons or {}),
                                      # reasons are router.FAILURE_KINDS (an older record's
                                      # 'EMPTY_RESPONSE' was the default for ANY blank answer)
                                      "causes_recorded": True,
                                      "source_revision": str(fields.get("source_revision") or "")}
        from backend.rag.atomic_state import write_json
        write_json(path, doc)
    except Exception as e:
        log.warning("narrative generation failure not recorded (%s): %s", report_type, e)


def _narrative_asset_path(session_id: str, report_type: str) -> str:
    """uploads/<case>/reports/<TYPE>.narrative.json -- the report-type narrative
    asset of THIS case (never keyed by ref_no, so never shared across cases)."""
    rt = str(report_type or "ILA").strip().upper()
    return os.path.join(os.path.dirname(_workspace_report_path(session_id, rt)),
                        "%s.narrative.json" % rt)


VISITS_BASIS_KEY = "_survey_visits_basis"


def _visits_of(fields: Dict[str, Any]) -> List[Dict[str, Any]]:
    try:
        v = json.loads((fields or {}).get("_survey_visits") or "[]")
    except (TypeError, ValueError):
        return []
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def visits_basis(fields: Dict[str, Any]) -> str:
    """The survey visits a narrative is written from ('25-07-2026|06-08-2026')."""
    from backend.rag.survey_visits import basis
    return basis(_visits_of(fields))


def _visits_required(fields: Dict[str, Any]) -> Optional[str]:
    """The visit basis a saved Fire narrative must carry to be current: only where TWO or
    more visits are established (the narrative is then written visit-wise). None with one
    visit or none: a narrative written before the visit rule stays current there."""
    return visits_basis(fields) if len(_visits_of(fields)) >= 2 else None


def _copy_visits_basis(values: Dict[str, Any]) -> str:
    """The visit basis a saved copy was written from (a report copy: the visits it carried)."""
    if VISITS_BASIS_KEY in (values or {}):
        return str(values.get(VISITS_BASIS_KEY) or "")
    return visits_basis(values) if (values or {}).get("_survey_visits") else ""


def _archive_narrative_asset(session_id: str, report_type: str, reason: str) -> str:
    """Keep the case's CURRENT narrative asset as a recoverable revision before anything
    replaces it: reports/history/<TYPE>.<when>.narrative.json + one index line (id, when,
    why, marker, source revision, sections). Never deletes, never rewrites a revision.
    Returns the revision id ('' when there was no finished asset to keep)."""
    path = _narrative_asset_path(session_id, report_type)
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f) or {}
    except (OSError, ValueError):
        return ""
    if not isinstance(doc, dict) or not str(doc.get(NARRATIVE_ASSET_KEY) or "").strip():
        return ""
    try:
        rt = str(report_type or "ILA").strip().upper()
        rid = "%s.%s" % (rt, datetime.now().strftime("%Y%m%dT%H%M%S%f"))
        hdir = os.path.join(os.path.dirname(path), "history")
        os.makedirs(hdir, exist_ok=True)
        from backend.rag.atomic_state import write_json
        write_json(os.path.join(hdir, rid + ".narrative.json"), doc)
        ipath = os.path.join(hdir, "index.json")
        try:
            with open(ipath, encoding="utf-8") as f:
                index = json.load(f)
        except (OSError, ValueError):
            index = []
        index = index if isinstance(index, list) else []
        index.append({"id": rid, "at": datetime.now().isoformat(timespec="seconds"), "reason": reason,
                      "marker": str(doc.get(NARRATIVE_ASSET_KEY) or ""),
                      "source_revision": str(doc.get("source_revision") or ""),
                      "sections": sorted(k for k in doc if not str(k).startswith("_")
                                         and k not in (NARRATIVE_ASSET_KEY, "source_revision")
                                         and str(doc.get(k) or "").strip())})
        write_json(ipath, index)
        return rid
    except Exception as e:
        log.warning("narrative asset not archived (%s): %s", report_type, e)
        return ""


def narrative_history(session_id: str, report_type: str) -> List[Dict[str, Any]]:
    """The case's earlier narrative revisions of this report type, oldest first (a read)."""
    try:
        with open(os.path.join(os.path.dirname(_narrative_asset_path(session_id, report_type)),
                               "history", "index.json"), encoding="utf-8") as f:
            index = json.load(f)
        return [r for r in index if isinstance(r, dict)] if isinstance(index, list) else []
    except (OSError, ValueError):
        return []


def _write_narrative_asset(session_id: str, report_type: str,
                           fields: Dict[str, Any], keys) -> None:
    """Persist the generated asset (its keys + completion marker), atomically,
    the moment it exists -- inside the narrative lock, so a renderer waiting on
    that lock reuses it instead of paying for a second, different one. The asset it
    replaces is kept first as a recoverable revision (reports/history)."""
    payload = {k: str(fields[k]) for k in keys if str(fields.get(k) or "").strip()}
    payload[NARRATIVE_ASSET_KEY] = str(fields.get(NARRATIVE_ASSET_KEY) or "")
    payload['source_revision'] = str(fields.get('source_revision') or '')
    if fields.get("_narrative_status"):
        payload["_narrative_status"] = fields["_narrative_status"]
    # the survey visits it was written from (a two-or-more-visit case re-reads it by them)
    payload[VISITS_BASIS_KEY] = visits_basis(fields)
    _archive_narrative_asset(session_id, report_type, "replaced by a new generation")
    gates = _narrative_gates(fields.get('_lifecycle_gates'))
    if gates:
        payload['_lifecycle_gates'] = json.dumps(gates, ensure_ascii=False)
    if str(fields.get(_NARRATIVE_REMOVED_KEY) or "").strip():
        # the generation's own guard removals: the read path names them from here
        payload[_NARRATIVE_REMOVED_KEY] = str(fields[_NARRATIVE_REMOVED_KEY])
    try:
        path = _narrative_asset_path(session_id, report_type)
        from backend.rag.atomic_state import write_json
        write_json(path, payload)
    except Exception as e:
        log.warning("narrative asset persist failed (%s): %s", report_type, e)


_NARRATIVE_STAGES = ('PRE_NARRATIVE', 'POST_NARRATIVE')
_NARRATIVE_REMOVED_KEY = "_narrative_removed"     # narrative_guard.REMOVED_KEY


def _narrative_gates(raw) -> Dict[str, Any]:
    """The narrative stages' lifecycle gates out of a `_lifecycle_gates` value."""
    try:
        gates = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except (TypeError, ValueError):
        return {}
    return {k: v for k, v in gates.items() if k in _NARRATIVE_STAGES} if isinstance(gates, dict) else {}


def _merge_narrative_gates(fields: Dict[str, Any], raw) -> None:
    """The narrative stages' gates (from a generation, or the asset that holds
    them) joined to the gates the prefetch recorded -- never replacing those."""
    new = _narrative_gates(raw)
    if not new:
        return
    try:
        cur = json.loads(fields.get('_lifecycle_gates') or '{}')
    except (TypeError, ValueError):
        cur = {}
    cur = cur if isinstance(cur, dict) else {}
    cur.update(new)
    fields['_lifecycle_gates'] = json.dumps(cur, ensure_ascii=False)


def _saved_narrative(session_id: str, report_type: str, keys,
                     ref_no: str = "", department: str = "", source_revision: str = "",
                     visits: Optional[str] = None) -> Dict[str, str]:
    """Report-type-specific narrative persisted for THIS report type only.

    Reads the workspace report (FSR.json / ILA.json) first, then the field
    cache's per-report-type snapshot. Never reads the other report type. A source
    whose completion marker belongs to older narrative rules of this profile is
    not read at all; a reusable marker is returned under NARRATIVE_ASSET_KEY.
    `visits`: where two or more survey visits are established (_visits_required), a copy
    is current only when it was written from exactly those visits.
    """
    out: Dict[str, str] = {}
    def current(values):
        return (not source_revision or values.get('source_revision') == source_revision) and \
               _marker_ok(values.get(NARRATIVE_ASSET_KEY), report_type, department) and \
               (visits is None or _copy_visits_basis(values) == visits)
    try:
        path = _workspace_report_path(session_id, report_type)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                doc = json.load(f) or {}
            sf = doc.get("fields") or {}
            so = doc.get("detailed_observations") or {}
            if (not doc.get('department') or str(doc['department']).casefold() == str(department).casefold()) and current(sf):
                for k in keys:
                    v = sf.get(k) or so.get(k)
                    if v and str(v).strip():
                        out[k] = str(v)
                if str(sf.get(NARRATIVE_ASSET_KEY) or "").strip():
                    out[NARRATIVE_ASSET_KEY] = str(sf[NARRATIVE_ASSET_KEY]).strip()
                    if _narrative_gates(sf.get('_lifecycle_gates')):
                        out['_lifecycle_gates'] = sf['_lifecycle_gates']
                    if str(sf.get(_NARRATIVE_REMOVED_KEY) or "").strip():
                        out[_NARRATIVE_REMOVED_KEY] = str(sf[_NARRATIVE_REMOVED_KEY])
                    # (Fire ILA) the source-language text the English backstop dropped
                    # from the saved sections: still named while they stand (_fire_fmt)
                    if str(sf.get(FIRE_LANG_REMOVED_KEY) or "").strip():
                        out[FIRE_LANG_REMOVED_KEY] = str(sf[FIRE_LANG_REMOVED_KEY])
    except Exception as e:
        log.debug("saved narrative read skipped (%s): %s", report_type, e)
    if _finished(out, keys):
        return out  # a completed asset owns its intentional empty sections
    # Only the narrative KEYS count: the marker, gates and removal records also sit in
    # `out`, and counting them let a saved report with a blank required section shadow
    # the complete asset (the Fire ILA's Nature & Extent printed blank, every read).
    def _lacking():
        return any(k not in out for k in keys) or NARRATIVE_ASSET_KEY not in out
    if _lacking():
        # the case's own asset file (written the moment a narrative is generated)
        try:
            path = _narrative_asset_path(session_id, report_type)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    snap = json.load(f) or {}
                if current(snap):
                    for k in keys:
                        v = snap.get(k)
                        if k not in out and v and str(v).strip():
                            out[k] = str(v)
                    if NARRATIVE_ASSET_KEY not in out and str(snap.get(NARRATIVE_ASSET_KEY) or "").strip():
                        out[NARRATIVE_ASSET_KEY] = str(snap[NARRATIVE_ASSET_KEY]).strip()
                    if _narrative_gates(snap.get('_lifecycle_gates')):
                        out.setdefault('_lifecycle_gates', snap['_lifecycle_gates'])
                    if str(snap.get(_NARRATIVE_REMOVED_KEY) or "").strip():
                        out.setdefault(_NARRATIVE_REMOVED_KEY, str(snap[_NARRATIVE_REMOVED_KEY]))
        except Exception as e:
            log.debug("narrative asset read skipped (%s): %s", report_type, e)
    if _finished(out, keys):
        return out
    if ref_no and _lacking():
        # The workspace report may predate this case's current run; the field
        # cache keeps a per-report-type snapshot keyed by ref_no.
        try:
            from backend.rag.field_cache import load_report_type_fields
            snap = load_report_type_fields(ref_no, report_type) or {}
            if current(snap):
                for k in keys:
                    v = snap.get(k)
                    if k not in out and v and str(v).strip():
                        out[k] = str(v)
                if NARRATIVE_ASSET_KEY not in out and str(snap.get(NARRATIVE_ASSET_KEY) or "").strip():
                    out[NARRATIVE_ASSET_KEY] = str(snap[NARRATIVE_ASSET_KEY]).strip()
        except Exception as e:
            log.debug("field-cache narrative read skipped: %s", e)
    if not _finished(out, keys):
        out.pop(NARRATIVE_ASSET_KEY, None)     # a marker with no section: never a finished asset
    return out


def _gen_report_narrative(req: "ReportRequest", fields: Dict[str, Any],
                          keys, depth: str) -> Dict[str, Any]:
    """Generate the report-type-specific narrative for the report being made.

    Returns fields and section failures, including unavailable source evidence.
    The disabled legacy pipeline returns {}. Never fabricates.
    """
    _req_dept = getattr(req, "department", "") or ""
    if (os.getenv("USE_REPO_PIPELINE", "false").lower() != "true"
            and not _fire_dept(_req_dept)):
        return {}
    if _is_fire_fsr(_req_dept, getattr(req, "report_type", "") or ""):
        # the Bajaj General Fire FSR's own prompts over the Fire evidence (repo_narrative)
        from backend.rag.repo_narrative import FIRE_FSR_DEPTH
        depth = FIRE_FSR_DEPTH
    try:
        from backend.rag.doc_repo import load_repo
        from backend.rag.repo_narrative import generate_narrative
        from backend.llm.router import get_router
        repo = load_repo(req.session_id)
        if not repo or not (repo.get("_cache_bundle") or any(
                isinstance(d, dict) and d.get("fields") for d in (repo.get("documents") or {}).values())):
            log.info("narrative gen skipped — no repo on disk for %s",
                     req.session_id)
            reason = ("OCR_SOURCE_INCOMPLETE" if re.search(r"OCR_(?:PAGE_|EMPTY_|TIMEOUT)|SOURCE_UNREADABLE",
                       str(fields.get("_coverage_notes") or "")) else
                      "SOURCE_REPOSITORY_MISSING" if not repo else "MISSING_SOURCE_EVIDENCE")
            return {"fields": {}, "failed": list(keys),
                    "failure_reasons": {k: reason for k in keys}}
        repo["_department"] = getattr(req, "department", "") or "Engineering"
        # the statement path reads the statement document's stored pages (the OCR
        # cache of this case's own upload, never a new OCR run)
        repo["_session_id"] = req.session_id
        _dept = getattr(req, "department", "") or ""
        if _fire_dept(_dept):
            # the Fire evidence package tells the case record's values from the documents'
            # by their provenance: the prefetch slot's own map (a read, never a run)
            try:
                from backend.rag.ingestion import IngestionPipeline
                repo["_prov"] = dict((IngestionPipeline(req.session_id).get_report_prefetch(
                    _dept) or {}).get("field_provenance") or {})
            except Exception:
                repo["_prov"] = {}
        # Stop sending once the provider/spending limit is known to refuse.
        # Fire ILA retains validated successes as a separate incomplete asset.
        return generate_narrative(
            repo, fields, get_router(), sub_type=req.sub_type,
            cache_bundle=repo.get("_cache_bundle", ""),
            only_missing=False, depth=depth, keys=set(keys), all_or_nothing=True,
        ) or {}
    except Exception as e:
        log.warning("narrative generation failed (keeping existing): %s", e)
        from backend.rag.narrative_status import exception_kind
        return {"fields": {}, "failed": list(keys),
                "failure_reasons": {k: exception_kind(e) + ":" + type(e).__name__ for k in keys}}


def _keep_complete_statement(new: Dict[str, Any], held: Dict[str, Any]) -> None:
    """Fire ILA: an explicit regeneration never replaces a COMPLETE statement record
    the case already holds with one whose read failed or came back INCOMPLETE: the
    held record and its English text are kept in the new narrative (`new`, in place)
    and the surveyor is told (statement_fidelity: `STATEMENT_REGENERATION_KEPT`)."""
    from backend.rag import statement_fidelity as _SF
    old = _SF.container(held.get(_SF.STATEMENT_KEY))["statements"]
    if not old or any(str(r.get("completeness") or "") != _SF.COMPLETE for r in old):
        return
    cur = _SF.container(new.get(_SF.STATEMENT_KEY))["statements"]
    if cur and not any(str(r.get("completeness") or "") == _SF.INCOMPLETE for r in cur):
        return
    # the container says so itself (persisted with the asset), so every read names it
    kept = dict(_SF.container(held[_SF.STATEMENT_KEY]), regeneration_kept="incomplete" if cur else "not completed")
    kept.pop("legacy_single", None)
    new[_SF.STATEMENT_KEY] = json.dumps(kept, ensure_ascii=False)
    for k in [k for k in new if _SF.is_text_key(k)]:
        new.pop(k)
    for i, r in enumerate(old):
        new[_SF.text_key(i)] = str(r.get("translation_english") or "")
    log.warning("fire statement regeneration incomplete - the complete statement on record is kept")


# One lock per (case, report type) around the on-demand narrative generation.
_NARRATIVE_LOCKS: Dict[Tuple[str, str], "threading.Lock"] = {}
# How many threads are holding or waiting on each of those locks. The table is
# bounded, and an entry is only ever dropped while nobody is using it: a sweep
# that measured "not held" instead would drop the lock of a thread sitting
# between its own setdefault and its acquire, and the next caller would create
# a SECOND lock for the same (case, report type) — the two narrative
# generations this lock exists to serialise would then run side by side and
# write different text into the same report.
_NARRATIVE_LOCK_USERS: Dict[Tuple[str, str], int] = {}
_NARRATIVE_LOCK_REG = threading.Lock()


def _acquire_narrative_lock(key: Tuple[str, str]) -> "threading.Lock":
    """The lock for this (case, report type), registered as in use."""
    with _NARRATIVE_LOCK_REG:
        if len(_NARRATIVE_LOCKS) > 64:
            for _k in [k for k in list(_NARRATIVE_LOCKS)
                       if k != key and not _NARRATIVE_LOCK_USERS.get(k)]:
                _NARRATIVE_LOCKS.pop(_k, None)
                _NARRATIVE_LOCK_USERS.pop(_k, None)
        _NARRATIVE_LOCK_USERS[key] = _NARRATIVE_LOCK_USERS.get(key, 0) + 1
        return _NARRATIVE_LOCKS.setdefault(key, threading.Lock())


def _release_narrative_lock(key: Tuple[str, str]) -> None:
    with _NARRATIVE_LOCK_REG:
        _n = _NARRATIVE_LOCK_USERS.get(key, 1) - 1
        if _n > 0:
            _NARRATIVE_LOCK_USERS[key] = _n
        else:
            _NARRATIVE_LOCK_USERS.pop(key, None)


def _resolve_narrative(req: "ReportRequest", fields: Dict[str, Any],
                       prov: Dict[str, Any], obs: Dict[str, Any],
                       generate: bool = True) -> List[str]:
    """Apply the report-type-specific narrative rules. Mutates fields/prov/obs.
    Returns the sections a generation the provider did not complete left MISSING
    (empty: nothing generated, or a finished generation).

    Rules:
      • The COMMON sections (header, regarding, preamble, about the insured,
        insured/policy/appointment/loss/project/security/survey particulars)
        are NOT touched here. They were generated once for the case and are
        reused by whichever report type is produced.
      • report_type == FSR
          → the four occurrence sections. Reuse the ones persisted for the FSR
            if present; regenerate them at FSR depth on force_regenerate.
      • report_type == ILA
          → ONE concise "Occurrence of Loss & Observation". Reuse the one
            persisted for the ILA if present; otherwise generate it now.
      • Neither report type ever reads the other's occurrence content.

    Manual edits are applied after this and still win.
    """
    rtype = (req.report_type or "ILA").upper()
    dept = getattr(req, "department", "Engineering") or "Engineering"
    force = bool(getattr(req, "force_regenerate", False))
    is_fsr = rtype == "FSR"
    keys = _narrative_keys(rtype, dept)

    # One on-demand generation per (case, report type). The PDF job and the
    # DOCX job are separate background tasks over the same report: fired within
    # the generation window they both found no saved ILA occurrence, both paid
    # to write one, and the two files then carried DIFFERENT text. The second
    # caller waits here and re-reads what the first one persisted.
    # Bounded: a (case, report type) lock nobody holds or waits on is dropped
    # rather than accumulated for the life of the server.
    failed: List[str] = []
    # the Engineering FSR's occurrence comes out of the case-level prefetch; the Fire FSR's
    # narrative is generated for that report, on demand, like the Fire ILA's
    _prefetch_fsr = rtype == "FSR" and not _is_fire_fsr(dept, rtype)
    if not generate:
        # A read: no generation, so nothing to serialise -- and a poll must never
        # sit behind a generation that holds the lock.
        _resolve_narrative_locked(req, fields, prov, obs, rtype, force, keys,
                                  _prefetch_fsr, False)
    else:
        _key = (req.session_id, rtype)
        _nl = _acquire_narrative_lock(_key)
        try:
            with _nl:
                from backend.rag.atomic_state import state_lock
                with state_lock(_narrative_asset_path(req.session_id, rtype)):
                    failed = _resolve_narrative_locked(req, fields, prov, obs, rtype, force,
                                                       keys, _prefetch_fsr, generate) or []
        finally:
            _release_narrative_lock(_key)
    _guard_report_narrative(req.session_id, fields, prov, rtype, dept, obs)
    return failed


def _guard_report_narrative(session_id: str, fields: Dict[str, Any], prov: Dict[str, Any],
                            report_type: str, department: str, obs=None) -> None:
    """The ONE read-path evidence contract for every report family: the Fire ILA's
    sections (with the statement gate), else the report type's sections AND the
    common case narrative (narrative_guard.prose_keys) -- before the Builder, the
    report data or a renderer sees them. A value the guard changes keeps the
    fingerprint of the text it rejected (`superseded_fp`), so an older Builder
    autosave of that text is never mistaken for the surveyor's own edit."""
    from backend.rag.narrative_guard import prose_keys
    fire = _is_fire_ila(department, report_type)
    keys = prose_keys(report_type, department)
    before = {k: fields.get(k) for k in keys if isinstance(fields.get(k), str)}
    if fire:
        _guard_fire_narrative(session_id, fields, prov)
    elif _is_fire_fsr(department, report_type):
        # the Fire department's whole read-time flow (read evidence, statement checks, evidence
        # package) over the Bajaj General Fire FSR's own sections
        _guard_fire_narrative(session_id, fields, prov, keys=keys, fire_flow=True)
    else:
        # the deterministic composition (finalise_ila_occurrence) is added after this
        _guard_fire_narrative(session_id, fields, prov, keys=keys)
    for k, old in before.items():
        if fields.get(k) != old:
            _mark_superseded(prov, k, [old])
    for k in list(obs or {}):
        if k in keys:
            obs[k] = fields.get(k, "")


def _text_fps(key: str, texts) -> set:
    """Fingerprints of model texts as stored AND as the Builder was handed them
    (styled): formatting never changes a fingerprint, an edit of the words does."""
    out = set()
    for t in texts or ():
        if isinstance(t, str) and t.strip():
            out.add(_fire_fp(t))
            out.add(_fire_fp(_report_style_fields({key: t}).get(key, t)))
    return {x for x in out if x}


def _mark_superseded(prov: Optional[Dict[str, Any]], key: str, texts) -> None:
    """Record model texts that are NOT the current narrative of `key` (rejected by
    the evidence contract, or a saved copy older rules / earlier evidence wrote):
    a Builder autosave equal to one is never the surveyor's own edit."""
    fps = _text_fps(key, texts)
    if prov is None or not fps:
        return
    cur = set((prov.get(key) or {}).get("superseded_fp") or ())
    prov[key] = dict(prov.get(key) or {}, superseded_fp=sorted(cur | fps))


def _narrative_copies(session_id: str, report_type: str, department: str,
                      ref_no: str = "") -> List[Dict[str, Any]]:
    """Every saved copy of this report type's narrative, UNFILTERED (the workspace
    report, the case's asset file, the field-cache snapshot). A read."""
    rt = str(report_type or "ILA").strip().upper()
    out: List[Dict[str, Any]] = []
    try:
        path = _workspace_report_path(session_id, rt)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                doc = json.load(f) or {}
            if (not doc.get("department")
                    or str(doc["department"]).casefold() == str(department).casefold()):
                vals = dict(doc.get("detailed_observations") or {})
                vals.update(doc.get("fields") or {})
                out.append(vals)
    except Exception as e:
        log.debug("workspace narrative copy unreadable: %s", e)
    try:
        path = _narrative_asset_path(session_id, rt)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                out.append(json.load(f) or {})
    except Exception as e:
        log.debug("narrative asset copy unreadable: %s", e)
    if ref_no:
        try:
            from backend.rag.field_cache import load_report_type_fields
            out.append(load_report_type_fields(ref_no, rt) or {})
        except Exception as e:
            log.debug("field-cache narrative copy unreadable: %s", e)
    return [c for c in out if isinstance(c, dict)]


def narrative_state(session_id: str, report_type: str, department: str,
                    fields: Dict[str, Any]) -> Tuple[str, str, Dict[str, List[str]]]:
    """(state, reason, superseded) of this report type's narrative -- a READ.

    state      'ready' when the fields carry a current asset; 'stale' when a saved
               asset exists but older narrative rules (NARRATIVE_RULES_CHANGED) or an
               earlier source revision (SOURCE_REVISION_CHANGED) wrote it -- it is
               never served, and regenerating it is the surveyor's explicit, billed
               decision; 'missing' when none was ever written.
    superseded {key: [fingerprint]} of every saved copy that is not current, so an
               autosave of one is never taken for the surveyor's edit."""
    rt = str(report_type or "ILA").strip().upper()
    keys = _narrative_keys(rt, department)
    ready = _finished(fields, keys) or all(str(fields.get(k) or "").strip() for k in keys)
    rev = str(fields.get("source_revision") or "")
    need_visits = _visits_required(fields) if _fire_dept(department) else None
    reason, superseded, gen_failed = "", {}, False
    for vals in _narrative_copies(session_id, rt, department,
                                  str(fields.get("ref_no") or fields.get("akg_ref") or "")):
        texts = {k: vals.get(k) for k in keys if str(vals.get(k) or "").strip()}
        marked = str(vals.get(NARRATIVE_ASSET_KEY) or "").strip()
        # a recorded failure, or a marker with no section (what the old rule saved for one)
        gen_failed = gen_failed or bool(vals.get(GENERATION_FAILED_KEY)) or bool(marked and not _finished(vals, keys))
        if not (texts or marked):
            continue
        why = ("" if _marker_ok(vals.get(NARRATIVE_ASSET_KEY), rt, department)
               else "NARRATIVE_RULES_CHANGED")
        # the same test _saved_narrative applies: against a case that has a revision, a copy
        # recording none (or another) is not current -- never 'missing', which would prepare
        # a paid narrative on its own and take an autosave of the old text for an edit
        if not why and rev and str(vals.get("source_revision") or "") != rev:
            why = "SOURCE_REVISION_CHANGED"
        if not why and need_visits is not None and _copy_visits_basis(vals) != need_visits:
            # two or more survey visits are established: a copy written without them (or from
            # other visits) is not the visit-wise narrative -- regenerated only on request
            why = "SURVEY_VISITS_CHANGED"
        if not why:
            continue                       # a current copy
        reason = reason or why
        for k, t in texts.items():
            if t != fields.get(k):
                superseded.setdefault(k, set()).update(_text_fps(k, [t]))
    # the text an applied AI revision replaced: an autosave of it is never an edit
    for a in _revision_attempts(session_id, rt):
        k, t = a.get("section"), a.get("replaced_text")
        if a.get("outcome") == "applied" and k in keys and isinstance(t, str) and t != fields.get(k):
            superseded.setdefault(k, set()).update(_text_fps(k, [t]))
    state = "ready" if ready else ("stale" if reason else "missing")
    if state == "missing" and gen_failed:
        reason = "GENERATION_FAILED"
    return state, (reason if state != "ready" else ""), {k: sorted(v) for k, v in superseded.items()}


def _fire_read_evidence(repo: Dict[str, Any], fields: Dict[str, Any], prov: Dict[str, Any]) -> None:
    """The Fire ILA's read-time evidence from the stored repo (repo_fill.
    fire_read_evidence: zero AI, idempotent). Telemetry-safe: a failure is named
    to the surveyor, never raised into a read."""
    try:
        from backend.rag.repo_fill import fire_read_evidence
        fire_read_evidence(repo, fields, prov)
    except Exception as e:
        log.warning("fire read-time evidence skipped: %s", e)


def _guard_fire_narrative(session_id: str, fields: Dict[str, Any],
                          prov: Dict[str, Any], keys=None, fire_flow: bool = False) -> None:
    """The EVIDENCE CONTRACT over a report's narrative AS READ (saved or new), before
    the Builder or a renderer sees it: every material claim of a model-written
    section is checked against the case's claim evidence (narrative_guard) and, for
    Fire, the statement passes its fidelity gate (statement_fidelity). `keys` names
    another report family's sections (Engineering / Marine ILA occurrence, the FSR
    sections); with `fire_flow` (the Bajaj General Fire FSR) they are checked through
    the Fire department's whole flow. Deterministic, zero AI, idempotent; a surveyor's
    own edit is applied after this and is never touched."""
    try:
        from backend.rag import narrative_guard as NG
        from backend.rag import statement_fidelity as SF
        from backend.rag.doc_repo import load_repo
        from backend.rag.repo_fill import _schedule_docs
        repo = load_repo(session_id) or {}
        if not keys and not fire_flow:
            from backend.rag.fire_ila_policy import recover_cached_schedule
            recover_cached_schedule(session_id, repo, fields, prov)
        if fire_flow:
            # the Fire FSR's bank readings: located by content in every active document at
            # build time (doc_repo), else read from the narrative bundle of an older build
            from backend.rag import fire_fsr as _BF
            fields[_BF.BANK_CANDIDATES_KEY] = json.dumps(_BF.bank_evidence_of(repo), ensure_ascii=False)
            # the case's ACTIVE documents by kind (the enclosure catalogue; a removed / pending / failed
            # document is no enclosure)
            from backend.rag.ingestion import active_documents, session_upload_dir
            _act = ([d["name"] for d in active_documents(session_id, with_hash=False)]
                    if os.path.isdir(session_upload_dir(session_id)) else None)
            fields[_BF.DOCUMENTS_KEY] = json.dumps(_BF.documents_of(repo, _act), ensure_ascii=False)
        if not str(repo.get("_cache_bundle") or "").strip():
            return
        contracts = _schedule_docs(repo)
        passages = NG.passages_from_bundle(repo["_cache_bundle"], contracts)
        fields[NG.EVENT_TIMES_KEY] = json.dumps(NG.event_times(passages), ensure_ascii=False)
        if keys and not fire_flow:
            NG.apply(fields, prov, NG.evidence_for(repo, fields, contracts, prov), keys=keys)
            return
        # the Fire ILA's read-time evidence (zero AI, from the stored repo): the
        # structured affected-item rows, the statement detection, the appointment
        # evidence, the documentary incident locations, the claim-bill arithmetic
        _fire_read_evidence(repo, fields, prov)
        # the statement's automated checks first: the guard reads the checked records
        # (a statement's English text is attributed testimony, never our observation)
        from backend.rag.ingestion import session_upload_dir
        SF.apply(fields, prov, repo, session_upload_dir(session_id))
        # the evidence package the narrative is written from (fire_evidence, zero AI): the
        # Builder's surveyor view and the composed report's consistency check read it
        try:
            from backend.rag import fire_evidence as FE
            fields[FE.PACKAGE_KEY] = json.dumps(FE.package(repo, fields, prov), ensure_ascii=False)
        except Exception as _pe:
            log.warning("fire evidence package skipped: %s", _pe)
        _fire_location_variants(fields, prov)
        _ev = NG.evidence_for(repo, fields, contracts, prov, fire_ila=True)
        NG.apply(fields, prov, _ev, **({"keys": keys} if keys else {}))
        if not keys and not fire_flow:
            from backend.rag.fire_ila_intelligence import enrich
            enriched, enriched_prov = enrich(fields, prov, repo)
            fields.update(enriched)
            prov.update(enriched_prov)
            # the Fire ILA section-writing contract (fire_ila_contract): no document names in
            # the normal narrative (attribution kept), each section inside its own job
            from backend.rag import fire_ila_contract as _FIC
            _FIC.apply(fields, prov, ours_available=bool(getattr(_ev, "survey_records", None)))
    except Exception as e:
        # The contract could not be checked: say so to the surveyor, never silently.
        log.warning("fire narrative evidence guard failed: %s", e)
        _n = [x.strip() for x in str(fields.get("_coverage_notes") or "").split(";")
              if x.strip() and not x.strip().startswith("NARRATIVE_GUARD_FAILED")]
        fields["_coverage_notes"] = "; ".join(_n + [
            "NARRATIVE_GUARD_FAILED: the narrative could not be checked against the "
            "evidence (%s) - review every narrative section" % type(e).__name__])


_FIRE_VARIANT_KEYS = ("fire_circumstances", "fire_nature_extent", "fire_observations",
                      "fire_pp_cause", "fire_semantic", "about_the_insured")


def _fire_location_variants(fields: Dict[str, Any], prov: Dict[str, Any]) -> None:
    """A place word the prefetch found misread in an unreliable transcription
    (FIRE_LOCATION_VARIANT: 'Near FTP' for the typed 'Near ETP') is corrected in the
    MODEL-written Fire prose, beside the word it follows. A surveyor's own text is never
    touched; the surveyor note stays. Deterministic, idempotent."""
    from backend.rag.repo_fill import location_variants
    from backend.rag import narrative_guard as NG
    for bad_txt, good_txt in location_variants(fields.get("_coverage_notes")):
        ta = re.findall(r"[A-Za-z0-9]+", bad_txt)
        tb = re.findall(r"[A-Za-z0-9]+", good_txt)
        pos = [i for i, (x, y) in enumerate(zip(ta, tb)) if x.lower() != y.lower()]
        if len(ta) != len(tb) or len(pos) != 1 or pos[0] == 0:
            continue
        i = pos[0]
        pat = re.compile(r"(\b%s\W+)%s\b" % (re.escape(ta[i - 1]), re.escape(ta[i])), re.I)
        for k in _FIRE_VARIANT_KEYS:
            v = fields.get(k)
            if not isinstance(v, str) or not v or \
                    str((prov.get(k) or {}).get("source") or "") in NG._MANUAL:
                continue
            nv = pat.sub(lambda m: m.group(1) + tb[i], v)
            if nv != v:
                fields[k] = nv


def _review_fire_edits(session_id: str, fields: Dict[str, Any],
                       prov: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Fire ILA, after the Builder's edits: a sentence the surveyor typed that states what
    only the statement records is named (narrative_guard.review_edits, NARRATIVE_EDIT_REVIEW)
    and printed as typed. Zero AI; a failure is logged, never raised into generation."""
    try:
        from backend.rag import narrative_guard as NG
        if not any(str((prov.get(k) or {}).get("source") or "") in NG._MANUAL for k in NG.EDIT_REVIEW_KEYS):
            return []
        from backend.rag.doc_repo import load_repo
        from backend.rag.repo_fill import _schedule_docs
        repo = load_repo(session_id) or {}
        if not str(repo.get("_cache_bundle") or "").strip():
            return []
        return NG.review_edits(fields, prov, NG.evidence_for(repo, fields, _schedule_docs(repo), prov,
                                                             fire_ila=True))
    except Exception as e:
        log.warning("narrative edit review skipped: %s", e)
        return []


_REVIEW_VIEW_KEYS = ("id", "kind", "code", "severity", "category", "section", "note", "text", "values",
                     "evidence", "action", "resolution", "status", "record")


def _release_review(report: Dict[str, Any], fields: Dict[str, Any], reported_conflicts: str,
                    edit_review: List[Dict[str, Any]], stmt_blockers: List[Dict[str, Any]],
                    finalize: bool = False, stale_edits: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Fire ILA, at generation: the release review over the report AS COMPOSED (the same
    gate as the conflicts, evidence_reconcile.confirmation_status). Every narrative
    finding and surveyor-edit review item, with its status, is recorded in
    report['release'] (surveyor / audit record, never printed); a FINAL issue with a
    CRITICAL or MAJOR item unresolved is refused -- 409 NARRATIVE_REVIEW_REQUIRED, before
    anything is written. Never changes a printed value."""
    from backend.rag.fire_evidence import FINDINGS_KEY as _FK, _jl as _fjl
    from backend.rag.evidence_reconcile import release_items, confirmation_status, CONFIRMATIONS_KEY
    findings = _fjl((((report or {}).get("fire_ila") or {}).get("values") or {}).get(_FK))
    if finalize and any(f.get("code") == "FIRE_ILA_VALIDATION_INCOMPLETE" for f in findings):
        raise HTTPException(409, {"code": "FIRE_ILA_VALIDATION_INCOMPLETE",
                                  "detail": "Fire ILA validation must complete before final issue; review confirmations cannot replace a failed check."})
    if (report or {}).get("fire_ila"):
        from backend.rag.fire_ila_intelligence import financial_blockers
        financial = financial_blockers(fields, (report or {}).get('field_provenance') or {})
        report.setdefault('release', {})['financial_blockers'] = financial
        if finalize and financial:
            raise HTTPException(409, {"code": "FINANCIAL_DECISION_REQUIRED",
                "detail": financial[0]['detail'], "financial_blockers": financial})
    items = release_items((report or {}).get("raw_fields") or fields, findings, edit_review, stmt_blockers,
                          stale_edits)
    st = confirmation_status({"_fact_conflicts": reported_conflicts}, fields.get(CONFIRMATIONS_KEY),
                             review=items)
    rel = report.setdefault("release", {})
    rel["narrative_consistency"] = findings
    rel["review_items"] = [{k: i.get(k) for k in _REVIEW_VIEW_KEYS} for i in st["review"]]
    rel["rejected_confirmations"] = st["rejected"]
    open_ = st["unresolved_review"]
    if open_ and finalize:
        from backend.rag.report_contract import diagnostic
        raise HTTPException(409, dict(diagnostic(
            "NARRATIVE_REVIEW_REQUIRED", "PRE_RENDER",
            detail="%d narrative finding(s) (%d critical) are not resolved by the surveyor's attributed "
                   "record; the report can be issued as a draft" % (
                       len(open_), sum(1 for i in open_ if i.get("severity") == "critical")),
            confirmation_required=True),
            review_items=[{k: i.get(k) for k in _REVIEW_VIEW_KEYS if k != "record"} for i in open_]))
    if open_ and rel.get("state") == "DRAFT":
        rel["state"] = "DRAFT_NARRATIVE_REVIEW_PENDING"
    return st


def fire_review_items(session_id: str, fields: Dict[str, Any], prov: Optional[Dict[str, Any]] = None,
                      saved: Optional[Dict[str, Any]] = None, photos: Optional[List[str]] = None,
                      stale_edits: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """The Builder's view of the release review (a READ, Fire ILA): the report as generation
    will compose it from the HANDED fields with the surveyor's SAVED Builder values applied by
    the same rule (`_apply_builder_edits`: only a real edit, never an autosave of a handed or
    superseded copy) -- its narrative findings, the review of the surveyor's own text and the
    statement blockers, each with its id, severity, evidence, action and status (open /
    resolved / info / statement_review). The ids are the ones generation names. Zero AI."""
    from backend.rag import statement_fidelity as _SF
    from backend.rag.fire_evidence import FINDINGS_KEY as _FK, _jl as _fjl
    from backend.rag.evidence_reconcile import release_items, confirmation_status, CONFIRMATIONS_KEY
    view, p2 = dict(fields or {}), {k: (dict(v) if isinstance(v, dict) else v) for k, v in (prov or {}).items()}
    typed: List[str] = []
    if saved:
        typed = _apply_builder_edits(ReportRequest(session_id=session_id, department="Fire", report_type="ILA",
                                                   sub_type="Fire"), view, p2,
                                     dict(saved, _fire_seed=view.get("_fire_seed", "")))
    vals = compose_fire_ila({"raw_fields": _fire_fmt(dict(view), as_typed=set(typed)), "field_provenance": p2,
                             "photo_paths": list(photos or [])})["values"]
    edits = _review_fire_edits(session_id, dict(view), p2) if typed else []
    try:
        blockers = _SF.release_blockers(_SF.statement_views(view, p2))
    except Exception:
        blockers = []
    items = release_items(view, _fjl(vals.get(_FK)), edits, blockers, stale_edits)
    return confirmation_status(view, view.get(CONFIRMATIONS_KEY), review=items)["review"]


def _partial_value_usable(key, value):
    if key in _JSON_PAYLOAD_KEYS:
        try:
            return isinstance(json.loads(value), dict if key == "fire_semantic" else (dict, list))
        except (ValueError, TypeError):
            return False
    from backend.rag.fire_narrative_completeness import unusable
    return not unusable(value)


def _read_partial_narrative(session_id, rtype, fields, prov, keys):
    """Reuse only validated successes of an unfinished Fire ILA on this evidence."""
    if "fire_pp_cause" not in keys:
        return {}
    if not str(fields.get("source_revision") or "").strip():
        return {}
    try:
        with open(_narrative_asset_path(session_id, rtype), encoding="utf-8") as stream:
            record = json.load(stream)
        partial = record.get("_partial_narrative") or {}
        if (partial.get("source_revision") != str(fields.get("source_revision") or "")
                or partial.get("rules") != narrative_marker(rtype, "Fire")):
            return {}
        values = {k: v for k, v in (partial.get("fields") or {}).items()
                  if k in keys and _partial_value_usable(k, v)}
        for k, v in values.items():
            if not str(fields.get(k) or "").strip() and (prov.get(k) or {}).get("source") not in ("manual", "user", "user_saved"):
                fields[k] = v
                prov[k] = {"source": "ila_partial"}
        if record.get(GENERATION_FAILED_KEY):
            fields["_narrative_status"] = partial.get("status", "{}")
        if partial.get("removed"):
            fields[_NARRATIVE_REMOVED_KEY] = partial["removed"]
        return values
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _save_partial_narrative(session_id, rtype, fields, prov, keys, made, failed):
    values = {k: v for k, v in made.items() if k in keys and k not in failed
              and str(v or "").strip() and _partial_value_usable(k, v)}
    # A failed refresh cannot replace an earlier complete section or a manual edit.
    for k, v in values.items():
        if not str(fields.get(k) or "").strip() and (prov.get(k) or {}).get("source") not in ("manual", "user", "user_saved"):
            fields[k] = v
            prov[k] = {"source": "ila_partial"}
    path = _narrative_asset_path(session_id, rtype)
    from backend.rag.atomic_state import write_json
    try:
        with open(path, encoding="utf-8") as stream:
            record = json.load(stream)
        record["_partial_narrative"] = {"fields": values, "source_revision": str(fields.get("source_revision") or ""),
                                         "rules": narrative_marker(rtype, "Fire"),
                                         "removed": made.get(_NARRATIVE_REMOVED_KEY, ""),
                                         "status": fields.get("_narrative_status", "{}")}
        write_json(path, record)
    except (OSError, ValueError, TypeError) as exc:
        log.warning("partial narrative persist failed: %s", type(exc).__name__)


def _resolve_narrative_locked(req, fields, prov, obs, rtype, force, keys,
                              is_fsr, generate: bool = True) -> None:
    dept = getattr(req, "department", "") or ""
    try:
        # saved copies older rules or earlier evidence wrote: never an "edit"
        for _k, _fps in narrative_state(req.session_id, rtype, dept, fields)[2].items():
            cur = set((prov.get(_k) or {}).get("superseded_fp") or ())
            prov[_k] = dict(prov.get(_k) or {}, superseded_fp=sorted(cur | set(_fps)))
    except Exception as _e:
        log.debug("superseded narrative copies not read: %s", _e)
    if not force:
        saved = _saved_narrative(
            req.session_id, rtype, keys,
            ref_no=str(fields.get("ref_no") or fields.get("akg_ref") or ""),
            department=dept, source_revision=str(fields.get('source_revision') or ''),
            visits=_visits_required(fields) if _fire_dept(dept) else None)
        marker = saved.pop(NARRATIVE_ASSET_KEY, "")
        _merge_narrative_gates(fields, saved.pop('_lifecycle_gates', ''))
        for k, v in saved.items():
            if (prov.get(k) or {}).get("source") in ("manual", "user", "user_saved"):
                continue
            fields[k] = v
            prov[k] = {"source": f"{rtype.lower()}_saved"}
            if k in ("incident_in_brief", "our_observations", "cause_of_loss"):
                obs[k] = v
        if marker:
            # Required sections passed _finished. Optional sections may be
            # absent; reads reuse this asset without a paid generation.
            fields[NARRATIVE_ASSET_KEY] = marker
            return
        # An FSR's occurrence also comes out of the case-level prefetch, so a
        # first FSR needs no call. An ILA's does not exist until it is asked
        # for, so generate it once and let it be persisted below. A profile whose
        # rules changed (_NARRATIVE_ASSET_VERSION) reuses only a marked asset.
        if is_fsr or (not _NARRATIVE_ASSET_VERSION.get(_narrative_profile(rtype, dept))
                      and any(str(fields.get(k, "")).strip() for k in keys)):
            return
        if not generate:
            _read_partial_narrative(req.session_id, rtype, fields, prov, keys)
            return                    # a READ never pays for a narrative

    if not generate:
        return  # even force_regenerate cannot authorize a paid read/render
    held = {}
    if _fire_dept(dept) and force:
        # the statement the case holds now (a current asset): a regeneration whose
        # statement read fails or comes back incomplete never replaces a complete one
        try:
            held = _saved_narrative(req.session_id, rtype, keys,
                                    ref_no=str(fields.get("ref_no") or fields.get("akg_ref") or ""),
                                    department=dept,
                                    source_revision=str(fields.get('source_revision') or ''))
        except Exception as _e:
            log.debug("held statement not read: %s", _e)
    partial = _read_partial_narrative(req.session_id, rtype, fields, prov, keys)
    requested = [k for k in keys if force or k not in partial]
    narr = _gen_report_narrative(req, fields, requested,
                                 depth="fsr" if is_fsr else "ila")
    if not narr:
        narr = {"fields": {}, "failed": list(requested),
                "failure_reasons": {k: "EMPTY_GENERATION_RESULT" for k in requested}}
    failed = sorted(set(narr.get("failed") or ()))
    _made = dict(narr.get("detailed_observations") or {}, **(narr.get("fields") or {}))
    _made = dict(partial, **_made)
    _prose = _prose_of(keys)
    if _is_fire_ila(dept, rtype):
        from backend.rag.fire_narrative_completeness import unusable
        reasons = narr.setdefault("failure_reasons", {})
        for key in {"fire_circumstances", "fire_nature_extent", "fire_observations", "fire_pp_cause"}.intersection(keys):
            if unusable(_made.get(key)):
                failed = sorted(set(failed) | {key})
                reasons.setdefault(key, "VALIDATION_MISSING_REQUIRED_SECTION")
        if "fire_semantic" in keys and not _partial_value_usable("fire_semantic", _made.get("fire_semantic")):
            failed = sorted(set(failed) | {"fire_semantic"})
            reasons.setdefault("fire_semantic", "MALFORMED_STRUCTURED_RESPONSE")
        from backend.rag.narrative_status import section_status
        status = section_status(keys, _made, failed, reasons)
        status["preliminary_reserve"] = {"state": "INTENTIONAL_MANUAL_ENTRY", "reason": "Surveyor reserve"}
        fields["_narrative_status"] = json.dumps(status, ensure_ascii=False)
    if failed or (_prose and not any(str(_made.get(k) or "").strip() for k in _prose)):
        # CLAUDE.md §8: a section the provider never completed is MISSING. No completion
        # marker and nothing written over a saved copy -- the read names the failure, and
        # the next generation is again the surveyor's explicit action.
        # Fire ILA successes remain resumable on this evidence, separately from
        # the last finished revision and without a completion marker.
        failed = failed or _prose
        if _is_fire_ila(dept, rtype) and not _finished(fields, keys):
            fields.pop(NARRATIVE_ASSET_KEY, None)
        log.warning("%s narrative NOT finished: the provider did not complete %s", rtype, ", ".join(failed))
        _record_generation_failure(req.session_id, rtype, fields, failed, narr.get("failure_reasons"))
        if _is_fire_ila(dept, rtype):
            _save_partial_narrative(req.session_id, rtype, fields, prov, keys, _made, failed)
        return failed
    narr["fields"] = dict(partial, **(narr.get("fields") or {}))
    if held.get("fire_statement"):
        _keep_complete_statement(narr.setdefault("fields", {}), held)
    _merge_narrative_gates(fields, (narr.get("fields") or {}).get("_lifecycle_gates"))
    if (narr.get("fields") or {}).get(_NARRATIVE_REMOVED_KEY):
        fields[_NARRATIVE_REMOVED_KEY] = narr["fields"][_NARRATIVE_REMOVED_KEY]
    src = f"{rtype.lower()}_narrative"
    for k, v in (narr.get("fields") or {}).items():
        if v and k in keys and (prov.get(k) or {}).get("source") not in ("manual", "user", "user_saved"):
            fields[k] = v
            prov[k] = {"source": src}
    for k, v in (narr.get("detailed_observations") or {}).items():
        if v and k in keys and (prov.get(k) or {}).get("source") not in ("manual", "user", "user_saved"):
            obs[k] = v
            fields[k] = v
            prov[k] = {"source": src}
    log.info("%s report-specific narrative generated (%s)", rtype,
             ", ".join(keys))
    # Persisted HERE, under the (case, report type) lock: a second renderer (the
    # PDF after the DOCX, or both jobs at once) waiting on the lock then finds the
    # marked asset and reuses it instead of paying for a second, different one.
    fields[NARRATIVE_ASSET_KEY] = narrative_marker(rtype, dept)
    _write_narrative_asset(req.session_id, rtype, fields, keys)


def _persist_report_type_narrative(fields: Dict[str, Any], prov: Dict[str, Any],
                                   report_type: str, keys) -> None:
    """Persist the report-type occurrence family as THE asset for this type.

    Written to the field cache's per-report-type snapshot, which is exactly
    where `_saved_narrative` looks first — so whatever generated it (the Report
    Builder opening the case, or the PDF job) the next reader reuses it instead
    of paying to write a second, different one.
    """
    ref = str(fields.get("ref_no") or fields.get("akg_ref") or "").strip()
    payload = {k: fields[k] for k in keys
               if str(fields.get(k) or "").strip()}
    if str(fields.get(NARRATIVE_ASSET_KEY) or "").strip():
        payload[NARRATIVE_ASSET_KEY] = str(fields[NARRATIVE_ASSET_KEY]).strip()
    if fields.get('source_revision'):
        payload['source_revision'] = fields['source_revision']
    if not (ref and payload):
        return
    try:
        from backend.rag.field_cache import save_fields as _fc_save
        _fc_save(ref, report_type, payload,
                 {k: prov.get(k, {"source": "on_demand_narrative"})
                  for k in payload})
    except Exception as e:
        log.debug("report-type narrative persist skipped: %s", e)


def _ensure_report_type_narrative(session_id: str, fields: Dict[str, Any],
                                  report_type: str = "ILA",
                                  sub_type: str = "Solar",
                                  department: str = "Engineering",
                                  generate: bool = True,
                                  regenerate: bool = False,
                                  ) -> Dict[str, Any]:
    """Return `fields` carrying the occurrence family of THIS report type.

    ONE authoritative asset, read by the Report Builder and by both renderers.
    The Builder used to read the case-level prefetch, which never contains
    `ila_occurrence` (it is generated on demand, per report type) — so the
    "Occurrence of Loss & Observation" box was empty while the PDF, which does
    run the on-demand path, printed bullets the surveyor never saw and could
    not edit. Both now go through the same resolve-then-persist path: reuse
    what is saved, generate only when nothing is saved, and persist what was
    generated so no second copy is ever written.
    """
    rtype = (report_type or "ILA").upper()
    keys = _narrative_keys(rtype, department)
    _fire = _is_fire_ila(department, rtype)
    out = dict(fields or {})
    if (not (regenerate and generate) and all(str(out.get(k) or "").strip() for k in keys)
            and not _NARRATIVE_ASSET_VERSION.get(_narrative_profile(rtype, department))):
        # Nothing to generate — but the evidence contract still runs (an FSR's
        # sections come from the prefetch: unchecked, the Builder was handed text
        # the report then removed, and its autosave printed it as an "edit"), and
        # the asset has to be FINAL before the Report Builder shows it. Idempotent.
        _guard_report_narrative(session_id, out, {}, rtype, department)
        return (finalise_ila_occurrence(out) if rtype != "FSR" and not _fire
                else out)
    try:
        req = ReportRequest(session_id=session_id, department=department,
                            report_type=rtype, sub_type=sub_type,
                            force_regenerate=bool(regenerate and generate))
        prov: Dict[str, Any] = {}
        failed: List[str] = []
        # The on-demand occurrence narrative is a billed call made OUTSIDE the
        # prefetch; without its own scope it reached no case ledger at all.
        from backend.llm.router import case_scope
        with case_scope(session_id, "report_narrative", report_type=rtype):
            if generate:
                failed = _resolve_narrative(req, out, prov, {})
            else:
                _resolve_narrative(req, out, prov, {}, generate=False)
        if rtype != "FSR" and not _fire:
            # The Report Builder must be handed the FINAL text — the same text
            # the PDF and the DOCX will print. Composing it here (and marking
            # it) is what removed the renderer-side append.
            finalise_ila_occurrence(out)
        if generate and not failed:      # an unfinished generation is never persisted as the asset
            _persist_report_type_narrative(out, prov, rtype, keys)
    except Exception as e:
        log.warning("occurrence asset resolution skipped (%s): %s", rtype, e)
    return out


_HEADER_PATHS = [
    os.path.join(PROJECT_ROOT,"Header.jpg"),  os.path.join(PROJECT_ROOT,"Header.jpeg"),
    os.path.join(PROJECT_ROOT,"storage","Header.jpg"),
    os.path.join(PROJECT_ROOT,"storage","Header.jpeg"),
]
_STAMP_PATHS = [
    os.path.join(PROJECT_ROOT,"Stamp.jpg"),   os.path.join(PROJECT_ROOT,"Stamp.jpeg"),
    os.path.join(PROJECT_ROOT,"storage","Stamp.jpg"),
    os.path.join(PROJECT_ROOT,"storage","Stamp.jpeg"),
]
def _find_image(paths):
    for p in paths:
        if p and os.path.exists(p): return p
    return None


# Cache trimmed images per source path+mtime so we only crop once per render run.
_TRIM_CACHE: Dict[str, str] = {}

def _trim_white_border(path, thresh=244):
    """Return a path to a copy of `path` with any near-white border cropped away,
    so the header/footer banners can be drawn truly edge-to-edge with no visible
    padding. If the image has no border (or PIL fails), the original path is
    returned unchanged. Result is cached for the process lifetime."""
    try:
        if not path or not os.path.exists(path):
            return path
        _key = f"{path}:{os.path.getmtime(path)}"
        if _key in _TRIM_CACHE and os.path.exists(_TRIM_CACHE[_key]):
            return _TRIM_CACHE[_key]
        import tempfile
        from PIL import Image as _PImg
        im = _PImg.open(path).convert("RGB")
        w, h = im.size
        gray = im.convert("L")
        # content mask: pixels darker than threshold count as "not white"
        mask = gray.point(lambda p: 255 if p < thresh else 0)
        bbox = mask.getbbox()
        if not bbox:
            _TRIM_CACHE[_key] = path
            return path
        l, t, r, b = bbox
        # If already flush to all edges, nothing to trim.
        if l <= 1 and t <= 1 and r >= w - 1 and b >= h - 1:
            _TRIM_CACHE[_key] = path
            return path
        cropped = im.crop(bbox)
        out = os.path.join(
            tempfile.gettempdir(),
            "akg_trim_" + re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(path)) + ".png")
        cropped.save(out)
        _TRIM_CACHE[_key] = out
        return out
    except Exception:
        return path


class ReportRequest(BaseModel):
    session_id: str = "my_workspace"
    selected_documents: Optional[list] = None
    manual_fields: Optional[Dict[str,Any]] = None
    deleted_fields: Optional[Dict[str, list]] = None   # {section_name: [field_key, ...]}
    # UI flexibility overrides (v24) — all optional, default empty
    custom_fields: Optional[Dict[str, list]] = None   # {section_name: [{key, label, value}, ...]}
    custom_sections: Optional[list] = None            # [{id, name, rows: [{key, label, value}, ...]}]
    hidden_sections: Optional[list] = None            # ["1. INSURED DETAIL", ...]
    photo_paths: Optional[list] = None                # absolute paths for Section 10
    header_overrides: Optional[Dict[str, str]] = None # {ref_no, date, regarding}
    # Blank = the format the case's own claim record names (resolve_report_profile);
    # a claim no format covers is CONFIRMATION_REQUIRED -- never a silent Engineering.
    department: str = ""
    report_type: str = "ILA"
    sub_type: str = ""
    insurer_name: str = ""
    include_observation: bool = True
    # When False (default), FSR will NOT re-run the expensive Sonnet narrative
    # if a rich preamble+occurrence is already present (so plain pdf/docx
    # downloads are fast and cost no tokens). The UI sets this True only on an
    # explicit "Regenerate" action after the user edits fields.
    force_regenerate: bool = False
    # FINAL issue (True) vs a preliminary draft (False): a final report is refused
    # while a critical material conflict is neither confirmed nor acknowledged by
    # the surveyor (evidence_reconcile.confirmation_status). A draft never is.
    finalize: bool = False

class ReportJobStartRequest(BaseModel):
    request: ReportRequest
    output_format: str = "pdf"

class ReportFieldsRequest(BaseModel):
    session_id: str = "my_workspace"
    selected_documents: Optional[list] = None
    use_cached: bool = True
    force_refresh: bool = False
    department: str = ""
    report_type: str = "ILA"
    sub_type: str = ""


# An explicitly requested department keeps the sub-type an older client relied on.
_DEFAULT_SUB_TYPE = {"engineering": "Solar", "fire": "Fire"}


def resolve_report_profile(session_id: str, department: str = "", report_type: str = "",
                           sub_type: str = "") -> Tuple[Optional[Tuple[str, str, str]], Dict[str, Any]]:
    """((department, report_type, sub_type), {}) for a report request, or (None, the
    profile state) when the request names no department and the case's own claim
    record names no format (upload.report_profile_state: CONFIRMATION_REQUIRED). A
    department the request names is used as named -- an explicit Engineering client
    is unchanged -- and nothing ever falls back to Engineering. A read: no provider."""
    dept = str(department or "").strip()
    rtype = str(report_type or "").strip().upper()
    sub = str(sub_type or "").strip()
    if not dept:
        from backend.api.upload import report_profile_state
        state = report_profile_state(session_id)
        if state.get("status") != "RESOLVED" or not state.get("department"):
            return None, state
        dept = state["department"]
        rtype = rtype or str(state.get("report_type") or "")
        sub = sub or str(state.get("sub_type") or "")
    return (dept, rtype or "ILA", sub or _DEFAULT_SUB_TYPE.get(dept.lower(), "")), {}


def _profile_or_409(session_id: str, department: str = "", report_type: str = "",
                    sub_type: str = "") -> Tuple[str, str, str]:
    """resolve_report_profile, or HTTP 409 REPORT_PROFILE_CONFIRMATION_REQUIRED: an
    unidentified claim is never prepared, billed or rendered on a guessed format."""
    prof, state = resolve_report_profile(session_id, department, report_type, sub_type)
    if prof is None:
        from backend.rag.report_contract import diagnostic
        raise HTTPException(409, dict(diagnostic(
            "REPORT_PROFILE_CONFIRMATION_REQUIRED", "PRE_INGEST",
            detail=str(state.get("reason") or "choose the report format that fits this loss"),
            confirmation_required=True), profile=state))
    _fsr_template_or_422(*prof)
    return prof


def _fsr_template_or_422(department: str, report_type: str, sub_type: str) -> None:
    """A Fire FSR is ONE named template (the Bajaj General format prints that insurer's name):
    a request that does not name it is refused -- never a guessed template."""
    if _is_fire_fsr(department, report_type):
        from backend.rag.report_schema import FIRE_FSR_TEMPLATES
        if sub_type not in FIRE_FSR_TEMPLATES:
            from backend.rag.report_contract import diagnostic
            raise HTTPException(422, diagnostic(
                "REPORT_PROFILE_UNSUPPORTED", "PRE_INGEST", confirmation_required=False,
                detail='Fire FSR template "%s" is not implemented (available: %s)'
                       % (sub_type, ", ".join(FIRE_FSR_TEMPLATES))))


def _set_job(jid,p): set_report_job(jid,p)
def _get_job(jid): return _db_get_report_job(jid)
def _update_job(jid,**kw): update_report_job(jid,**kw)

def _expire_stale(session_id):
    now = datetime.utcnow()
    stale = max(120, int(os.getenv("REPORT_MAX_GENERATION_TIME_SEC","300")) * 2)
    for j in list_report_jobs_by_session(session_id, limit=50):
        if j.get("status") not in {"queued","running"}: continue
        ts = j.get("started_at") or j.get("created_at")
        if not ts: continue
        try:
            started = datetime.fromisoformat(ts.replace("Z","").replace("+00:00",""))
            if (now-started).total_seconds() > stale:
                _update_job(j.get("id"), status="failed", completed_at=now.isoformat(), error="Auto-failed stale job")
        except Exception: pass

# \xa0 (nbsp) and \xad (soft hyphen) come in from OCR/website API and break
# word wrapping, Title-casing and comma splitting — normalise them here so
# every consumer (both renderers) sees plain text.
_GC = re.compile(r"[■□▫◆◇\xad\x00-\x08\x0b\x0c\x0e-\x1f]")
# Any bullet-ish glyph the LLM/OCR may emit gets normalized to the dot bullet
# BEFORE garbage-stripping (previously ● ▪ ○ were DELETED as garbage, which
# merged bullet points onto one line with no marker left to split on).
# NOTE: \u25e6 (white bullet) deliberately NOT in this list \u2014 it is the
# child-bullet marker emitted by _split_loss_spec and must survive _gc
# (both renderers draw it as a deeper-indented bullet).
_BULLET_ALTS = "\u27a4\u25cf\u25aa\u25cb\u25ba\u2023\u2219\u2043"  # ➤ ● ▪ ○ ► ‣ ◦ ∙ ⁃

def _listify(s: str) -> str:
    """Expand a stringified Python/JSON list (e.g. policy_excess saved as
    "['5% of claim...', '10%...']") into dot-bullet lines. Non-list strings
    (including placeholders like "[To be provided by the surveyor]") pass
    through unchanged."""
    t = s.strip()
    if len(t) >= 4 and t[0] == "[" and t[-1] == "]":
        try:
            import ast
            obj = ast.literal_eval(t)
            if isinstance(obj, (list, tuple)) and obj and \
               all(isinstance(x, (str, int, float)) for x in obj):
                items = [str(x).strip() for x in obj if str(x).strip()]
                if items:
                    return "\n".join(
                        it if it.startswith(("\u2022", "\u27a4")) else f"\u2022 {it}"
                        for it in items)
        except Exception:
            pass
    return s

def _dotify(s: str) -> str:
    """listify + normalize every bullet glyph to the dot bullet. Preserves
    internal newlines; no strip (safe for deep structures)."""
    s = _listify(s)
    for ch in _BULLET_ALTS:
        s = s.replace(ch, "\u2022")
    return s

# -- Date format: every date printed in the report is dd-mm-yyyy ----------
# Source data mixes yyyy-mm-dd, dd/mm/yyyy and "12 May 2025". Normalised at the
# shared text choke points (_gc + both renderers' inline-markup helpers) so
# section fields, narrative prose and observations all come out the same.
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE_TOKEN_RE = re.compile(
    r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b"                                # yyyy-mm-dd
    r"|\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b"                              # dd-mm-yyyy
    r"|\b(\d{1,2})\s*(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3,9})\.?,?[\s-]+(\d{4})\b"  # 12 May 2025
    r"|\b([A-Za-z]{3,9})\.?[\s-]+(\d{1,2})(?:st|nd|rd|th)?,?[\s-]+(\d{4})\b")       # May 12, 2025


def _norm_dates(s):
    """Rewrite every recognisable date token in *s* as dd-mm-yyyy. Anything that
    is not a valid calendar date (policy numbers, ratios) is left untouched."""
    if not s:
        return s
    s = str(s)
    if not any(ch.isdigit() for ch in s):
        return s
    import datetime as _dt

    def _sub(m):
        g = m.groups()
        try:
            if g[0]:                       # yyyy-mm-dd
                y, mo, d = int(g[0]), int(g[1]), int(g[2])
            elif g[3]:                     # dd-mm-yyyy / dd-mm-yy
                d, mo, y = int(g[3]), int(g[4]), int(g[5])
                if y < 100:
                    y += 2000
            elif g[6]:                     # 12 May 2025
                d, mo, y = int(g[6]), _MONTHS.get(g[7][:3].lower(), 0), int(g[8])
            else:                          # May 12, 2025
                d, mo, y = int(g[10]), _MONTHS.get(g[9][:3].lower(), 0), int(g[11])
            _dt.date(y, mo, d)
        except (ValueError, TypeError):
            return m.group(0)
        return "%02d-%02d-%04d" % (d, mo, y)

    return _DATE_TOKEN_RE.sub(_sub, s)


# The Date of Survey FIELD prints with this attribution, in every department
# (Engineering Survey Particulars, Fire Claim Details), through this one helper.
# Only a real date gets it: a blank, a placeholder or an unparseable value is
# printed as it is. Idempotent -- a value already carrying it (or the old
# "recieved" misspelling) is normalised, never doubled. The stored field stays
# a plain date, so every date calculation reads a date.
SURVEY_DATE_SUFFIX = "(As per Instruction received by the Insured Representative)"
_SURVEY_SUFFIX_RE = re.compile(
    r"\s*\(\s*as\s+per\s+instruction\s+rece?i?e?ved\s+by\s+the\s+insured\s+"
    r"representative\s*\)", re.I)


def survey_date_display(v) -> str:
    s = _SURVEY_SUFFIX_RE.sub("", str(v or "")).strip()
    if not s or _parse_dmy(s) is None:
        return s
    return f"{_norm_dates(s)} {SURVEY_DATE_SUFFIX}"


# Handwritten forms are ticked, and cloud OCR returns the real glyphs (✓ ✗ ☑).
# Neither Calibri nor Times has them in the WinAnsi/TTF subset the PDF writer
# uses, so they print as black/NUL boxes. Carry the MEANING, not the glyph.
_TICK_MAP = {
    "✓": "Yes", "✔": "Yes", "☑": "Yes", "✅": "Yes",
    "√": "Yes",                       # OCR often reads a tick as √
    "✗": "No", "✘": "No", "☒": "No", "❌": "No",
    "☐": "-",                         # empty checkbox
}
_TICK_RE = re.compile("[" + "".join(_TICK_MAP) + "]")


def _glyph_safe(s: str) -> str:
    """Replace glyphs the report fonts cannot draw, and drop control chars."""
    if not s:
        return s
    if _TICK_RE.search(s):
        s = _TICK_RE.sub(lambda m: _TICK_MAP[m.group(0)], s)
    # OCR of a scanned schedule returns LaTeX-ish maths glyphs the report fonts
    # have no outline for, so "25^\u2218C" printed as "25^<box>C". Map them onto
    # the typographic character that means the same thing.
    s = (s.replace("^\u2218", "\u00b0").replace("\u2218", "\u00b0")
          .replace("\u2103", "\u00b0C").replace("\u2109", "\u00b0F"))
    # NUL / control characters reach here from OCR and render as boxes
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)


# ── Formal opening lines ──────────────────────────────────────────────────────
# The model likes to open a paragraph with "We understand that ..." — a hedge
# that reads like a draft, not a surveyor's report. The rest of the sentence is
# fine, so only the opener is rewritten: when the sentence is about the insured
# it becomes "M/s <Insured> ...", otherwise the hedge is simply dropped and the
# sentence starts on its own subject. Applied at the shared text choke point so
# every section, both renderers and every re-render get it.
_INSURED_NAME = ContextVar('report_insured_name', default='')

_HEDGE_RE = re.compile(
    # sentence start, optionally behind a bullet marker ("• We understand ...")
    r"((?:^|(?<=[.!?\n]))[ \t]*(?:[•➤◦\-\*]\s*)?)"
    r"(?:we\s+(?:understand|are\s+given\s+to\s+understand|were\s+informed|"
    r"are\s+informed|note)\s+that|it\s+(?:is|was)\s+understood\s+that|"
    r"as\s+(?:we\s+)?understood(?:\s+by\s+us)?[,]?)\s+", re.I)
_INSURED_LEAD_RE = re.compile(r"^(?:the\s+)?insured(?:'s)?\b", re.I)


def _formal_openers(s: str) -> str:
    """Drop hedging openers; name the insured where the sentence is about them."""
    if not s or "nderstand" not in s and "nformed" not in s and "we note that" not in s.lower():
        return s

    out = []
    pos = 0
    for m in _HEDGE_RE.finditer(s):
        out.append(s[pos:m.start()])
        head = m.group(1) or ""
        tail = s[m.end():]
        nm = _INSURED_NAME.get().strip().rstrip(".,")
        im = _INSURED_LEAD_RE.match(tail)
        if im and nm:
            lead = nm if nm.lower().startswith("m/s") else f"M/s {nm}"
            if im.group(0).lower().endswith("'s"):
                lead += "'s"
            out.append(head + lead)
            pos = m.end() + im.end()
        else:
            # no insured to name — drop the hedge, capitalise what follows
            out.append(head)
            pos = m.end()
            if tail[:1].islower():
                out.append(tail[0].upper())
                pos += 1
    out.append(s[pos:])
    return "".join(out)


def _gc(v, english: bool = True):
    """The shared text choke point - every value both renderers print.

    The canonical layer runs here so a value that reached the report model
    before these rules existed (a cached narrative, a saved report being
    re-rendered) still prints English, with canonical money and canonical
    list markers. The primary fix is upstream in report_prefetch._clean;
    this is the backstop, and every function it calls is idempotent.
    `english=False` keeps text in another script (a JSON payload's cell, _gc_payload).
    """
    s = _formal_openers(_glyph_safe(_norm_dates(
        _GC.sub("", _dotify(str(v or "")).replace("\xa0", " ")).strip())))
    return normalize_list_text(money_in_text(strip_extraction_language(to_english_text(s) if english else s)))


_JSON_OBJECT_TEXT_RE = re.compile(r"\s*(?:\[\s*\{|\{)")


def _gc_payload(v) -> str:
    """_gc for a JSON payload (the Builder's affected-items table). One carrying another
    script is normalised CELL BY CELL with that text kept: the backstop over the JSON text
    as a whole drops it with the rest of its line -- the surveyor's table and every edit of
    it were lost (the report-language check names a cell left in another language). An
    English payload takes _gc exactly as before."""
    s = str(v or "")
    if not has_non_english(s):
        return _gc(s)
    try:
        obj = json.loads(s)
    except ValueError:
        return _gc(s)

    def walk(x):
        if isinstance(x, str):
            return _gc(x, english=False)
        if isinstance(x, list):
            return [walk(i) for i in x]
        return {k: walk(i) for k, i in x.items()} if isinstance(x, dict) else x
    return json.dumps(walk(obj), ensure_ascii=False)

# Field-heading labels (left column) must never carry a leading bullet/dot —
# bullets belong only in value cells.
_LBL_BULLET_RE = re.compile(r"^[\s•➤●▪▫○►‣◦∙⁃\-\*]+")
def _gl(label): return _LBL_BULLET_RE.sub("", _gc(label)).strip()


# ── Canonical list lines, ONE predicate for both renderers ───────────────────
# A list item is a line carrying a canonical marker: the dot bullet, the
# sub-bullet, or the SOURCE's own ordered marker ("1.", "a)", "iv."). The
# renderers used to test for the bullet glyphs alone, so a genuinely numbered
# item got no hanging indent and, when extraction had flattened a run onto one
# line, was never split back apart. backend/rag/report_text decides the KIND;
# these two helpers are only how the renderers ask about it.
_ORDERED_LINE_RE = re.compile(
    r"^\(?(?:\d{1,3}|[a-zA-Z]|[ivxlcIVXLC]{1,5})[.)]\s+")
_LEAD_TAG_RE = re.compile(r"^(?:\s*<[^>]+>)*\s*")


_MARKER_GLYPHS = ("•", "➤", "◦")


def _list_marker(line):
    """("kind", "marker") for a list line, else ("", ""). Markup-tolerant, so a
    line opening with <b> is still recognised."""
    t = _LEAD_TAG_RE.sub("", str(line or ""))
    if t[:1] == "◦":
        return "sub", "•"
    if t[:1] in ("•", "➤"):
        return "bullet", "•"
    m = _ORDERED_LINE_RE.match(t)
    if m:
        return "ordered", m.group(0).strip()
    return "", ""


def _is_marker_line(line):
    return bool(_list_marker(line)[0])


def _multi_items(v):
    """True when a value holds two or more list items.

    Canonical values carry one item per line; a legacy/cached value may still
    have them inline, so the glyph count is kept as a second signal."""
    v = str(v or "")
    if sum(1 for ln in v.splitlines() if _is_marker_line(ln)) >= 2:
        return True
    return (v.count("➤") + v.count("•")) >= 2

# Long addresses (insured/insurer) break at commas, not mid-word: greedily
# pack comma segments into lines of at most _ADDR_WRAP_LEN chars, each line
# ending on a comma except the last. A single segment longer than the limit
# stays whole (the renderer soft-wraps it).
_ADDR_WRAP_LEN = 55

def _wrap_address_lines(text, max_len=_ADDR_WRAP_LEN):
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_len or "," not in text:
        return [text]
    segs = [s.strip() for s in text.split(",") if s.strip()]
    lines, cur = [], ""
    for s in segs:
        cand = f"{cur}, {s}" if cur else s
        if cur and len(cand) > max_len:
            lines.append(cur + ",")
            cur = s
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines

# -- Global report typography (single source of truth, both renderers) ----
# Body font/size, line + paragraph spacing and the page margin are set here and
# consumed by BOTH the PDF and the DOCX renderer, so the two stay identical.
REPORT_FONT         = "Bookman Old Style"
# TTF basenames for the PDF, in (regular, bold, italic, bold-italic) order.
REPORT_FONT_FILES   = ("BOOKOS.TTF", "BOOKOSB.TTF", "BOOKOSI.TTF", "BOOKOSBI.TTF")
REPORT_FONT_PT      = 11
REPORT_LINE_SPACING = 1.5           # Word "1.5 lines" / PDF leading = pt * 1.5
REPORT_PARA_SPACE_PT = 6           # gap between paragraphs (0.5 line at 12pt)
# Phase 15: an ILA is held to its page target by CONTENT, not by typography —
# same font, same 1.5 spacing, same paragraph gaps as an FSR. The levers are the
# budgets below plus the shorter ILA narrative prompts in repo_narrative.
REPORT_MARGIN_CM    = 1.2          # equal on all four sides
# Banner sizes. None = full page width at the image's true aspect (no
# distortion). Set a number (cm) to force a height - the banner stays full
# width, so a forced value compresses it vertically.
HEADER_BANNER_H_CM  = None
FOOTER_BANNER_H_CM  = None

_BODY_FONTS = None


def _regarding_indent_cm() -> float:
    """Width of the bold 'Regarding: ' label in the body font, in cm. The DOCX
    hanging indent uses it so the label never wraps when the font changes."""
    try:
        from reportlab.pdfbase import pdfmetrics
        bf = _register_report_font()[0]
        return round(pdfmetrics.stringWidth("Regarding:  ", bf, REPORT_FONT_PT) / 72 * 2.54, 2)
    except Exception:
        return 2.1


def _register_report_font():
    """Register the report body font (regular/bold/italic/bold-italic) for the
    PDF and return (bold, normal). Falls back to the built-in Times faces when
    the TTFs are not on this host, so behaviour is unchanged off Windows."""
    global _BODY_FONTS
    if _BODY_FONTS is not None:
        return _BODY_FONTS
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    _r, _b, _i, _bi = REPORT_FONT_FILES
    faces = [("AKGBody", _r), ("AKGBody-Bold", _b),
             ("AKGBody-Italic", _i), ("AKGBody-BoldItalic", _bi)]
    try:
        got = {}
        for name, fn in faces:
            for root in (r"C:\Windows\Fonts",
                         os.path.join(PROJECT_ROOT, "storage", "fonts")):
                path = os.path.join(root, fn)
                if os.path.exists(path):
                    pdfmetrics.registerFont(TTFont(name, path))
                    got[name] = True
                    break
        if "AKGBody" in got:
            b = "AKGBody-Bold" if "AKGBody-Bold" in got else "AKGBody"
            i = "AKGBody-Italic" if "AKGBody-Italic" in got else "AKGBody"
            bi = "AKGBody-BoldItalic" if "AKGBody-BoldItalic" in got else b
            # <b>/<i> inside a Paragraph resolve through the family map
            pdfmetrics.registerFontFamily("AKGBody", normal="AKGBody", bold=b,
                                          italic=i, boldItalic=bi)
            _BODY_FONTS = (b, "AKGBody")
            return _BODY_FONTS
    except Exception:
        pass
    _BODY_FONTS = ("Times-Bold", "Times-Roman")
    return _BODY_FONTS


# ── Devanagari in the PDF ─────────────────────────────────────────────────
# Times-Roman has no Devanagari glyphs, so Hindi OCR text printed as black
# boxes. Register a Unicode TTF once and wrap any Devanagari run in a
# <font> tag (reportlab has no per-glyph fallback). If no font is present
# (non-Windows host) the wrapper is a no-op and behaviour is unchanged.
_DEV_FONT = None
def _register_dev_font():
    global _DEV_FONT
    if _DEV_FONT is not None:
        return _DEV_FONT
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for path, idx in ((r"C:\Windows\Fonts\Nirmala.ttc", 0),
                      (r"C:\Windows\Fonts\mangal.ttf", None),
                      (os.path.join(PROJECT_ROOT, "storage", "fonts",
                                    "NotoSansDevanagari-Regular.ttf"), None)):
        try:
            if not os.path.exists(path):
                continue
            kw = {"subfontIndex": idx} if idx is not None else {}
            pdfmetrics.registerFont(TTFont("AKGDev", path, **kw))
            _DEV_FONT = "AKGDev"
            return _DEV_FONT
        except Exception:
            continue
    _DEV_FONT = ""
    return _DEV_FONT

# FIRE-1 real-document correction: EVERY Indic script block (Devanagari U+0900 through Sinhala
# U+0DFF -- Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam ...), not only
# Devanagari: the registered Unicode font (Nirmala UI covers them all) renders the glyphs instead of
# empty boxes. ReportLab has no complex-script shaping engine here (no uharfbuzz), so conjuncts are
# drawn unshaped; the DOCX carries the exact text and the release review names any source-script
# text left in an English report. No font file is bundled.
_DEV_RUN_RE = re.compile(r"[ऀ-෿][ऀ-෿\s]*")

def _dev_font_wrap(s: str) -> str:
    if not s or not _DEV_RUN_RE.search(s):
        return s
    fn = _register_dev_font()
    if not fn:
        return s
    return _DEV_RUN_RE.sub(lambda m: f'<font name="{fn}">{m.group(0)}</font>', s)

# Fields whose values are narrative prose: figures/dates/% get auto-bolded.
_RICH_KEYS = {"preamble", "about_the_insured", "item_description",
              "affected_item_specification", "affected_items_specification",
              "nature_extent_of_damage",
              "observation_and_findings", "incident_in_brief", "cause_of_loss",
              "our_observations", "ila_occurrence",
              "insured_claim", "underwriter_liability",
              # P6: policy lists carry <b> headings (and policy_excess a bold
              # parent bullet). Without these the tags print literally in DOCX.
              "policy_excess", "policy_clauses", "policy_warranties",
              "policy_conditions", "policy_exclusions", "policy_addon_covers",
              "breach_of_warranty"}
# ALL-CAPS values from the website API rendered as normal Title Case.
_CAPS_KEYS = {"insured", "insurer", "location_of_loss", "windmill_location",
              "place_held", "place_held_at", "held_in_presence_of",
              "affected_item_name",
              "erection_project_location", "solar_risk_location",
              "solar_project_location", "wtg_location", "wtg_project_location",
              "risk_location",
              "type_of_policy"}
# Keys whose value shouts one WORD at a time ("OTHER Policy") rather than as a
# whole block — see _smart_caps(word_wise=True).
_WORDCAPS_KEYS = {"type_of_policy"}

# The photographs strip carries no section number (it is an appendix, not a
# numbered section of the report body). The numbered string stays the key used
# by hidden_sections / the UI, so only the printed title drops the number.
_PHOTO_TITLE = "PHOTOGRAPHS"

# Bold the "Annexure: <label>" citation wherever it appears — WITH a hugging
# paren "(Annexure: FIR)" OR without one "attached as Annexure: PO)". Only the
# citation text itself is captured (parentheses excluded), so surrounding
# "(attached as ...)" parens stay unbolded and no trailing ')' is swept in.
_ANNEX_RE = re.compile(r"Annexure:\s*(?:[^()\n]|\([^()\n]*\))*(?:[^()\s\n]|\([^()\n]*\))")
_ANNEX_TAG_RE = re.compile(r"\s*\[[A-Z_ ]{2,}\]\s*(?=\))")
# figures worth bolding: Rs/INR amounts, bare big numbers with separators,
# percentages, dd.mm.yyyy / dd-mm-yyyy / dd/mm/yyyy dates, invoice-style nos.
_FIG_RE = re.compile(
    r"(?:Rs\.?\s?|INR\s?)[\d,]+(?:\.\d+)?(?:/-)?"
    r"|\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b"
    # a range must be matched WHOLE ("10 to 15%"), otherwise only the second
    # number carries the unit and only that half ends up bold
    r"|\b\d+(?:\.\d+)?\s*(?:to|–|—|-)\s*\d+(?:\.\d+)?\s?%"
    r"|\b\d+(?:\.\d+)?\s?%"
    r"|\b\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\b")

_CAPS_KEEP = frozenset(("GSTIN", "PIN", "IFSC", "CIN", "PAN", "GST", "NH", "SH", "MIDC", "GIDC",
                        "RIICO", "SIDCO", "UPSIDC", "HSIIDC"))


def _party_caps(v: str) -> str:
    """_smart_caps of a party value, then of each ADDRESS line on its own: a
    mixed-case name must not leave a SHOUTING address under it. The name line keeps
    the whole-value rule (a legal name is never re-cased on its own)."""
    lines = _smart_caps(str(v or "")).split("\n")
    return "\n".join(lines[:1] + [_smart_caps(ln) for ln in lines[1:]])


def _smart_caps(v: str, word_wise: bool = False) -> str:
    """ALL-CAPS blocks -> Title Case. Leaves mixed-case values untouched.

    word_wise fixes each shouting WORD even in a mixed-case string. Used only
    for _WORDCAPS_KEYS: the API supplies "OTHER", which the pipeline turns into
    "OTHER Policy" — mixed case overall, still shouting on the page. It is not
    the default because an acronym inside a normal sentence ("HDFC ERGO") would
    be lower-cased with it.
    """
    s = str(v or "")
    letters = [c for c in s if c.isalpha()]
    if not letters:
        return s
    if sum(c.isupper() for c in letters) / len(letters) < 0.7:
        if not word_wise:
            return s
        return "".join(
            p if (p.isspace() or not p.isalpha() or not p.isupper() or len(p) < 3)
            else p.capitalize()
            for p in re.split(r"(\s+)", s))
    def fix_word(w):
        if any(c.isdigit() for c in w):
            return w
        if w.upper().strip(",.:;") in _CAPS_KEEP:
            return w.upper()                       # GSTIN / PIN / IFSC: identifiers' labels
        if w.upper() in {"M/S", "M/S.", "LTD", "LTD.", "PVT", "PVT.", "LLP",
                         "INDIA", "CO", "CO.", "GST", "PAN", "NO", "NO."}:
            return {"M/S": "M/s", "M/S.": "M/s.", "LTD": "Ltd", "LTD.": "Ltd.",
                    "PVT": "Pvt", "PVT.": "Pvt.", "LLP": "LLP", "INDIA": "India",
                    "CO": "Co", "CO.": "Co.", "GST": "GST", "PAN": "PAN",
                    "NO": "No", "NO.": "No."}[w.upper()]
        # handle slash-joined names: ABHISHEK/GARGI -> Abhishek/Gargi
        if "/" in w and w.replace("/", "").isalpha():
            return "/".join(part.capitalize() for part in w.split("/"))
        if "-" in w.strip("-,.") and w.replace("-", "").strip(",.").isalpha():
            return "-".join(fix_word(part) if part else part for part in w.split("-"))
        # dotted initials stay initials: "A.K" / "U.P." never become "A.k" / "U.p."
        if re.fullmatch(r"(?:[A-Za-z]\.)+[A-Za-z]?\.?,?", w):
            return w.upper()
        return w.capitalize() if len(w) > 2 else (w.capitalize() if w.isalpha() else w)
    # split on any run of whitespace (nbsp included) but keep it, so odd
    # OCR spacing does not glue a whole line into one "word"
    out, prev = [], ""
    for p in re.split(r"(\s+)", s):
        if p.isspace() or not p:
            out.append(p)
            continue
        core = p.strip(",.:;")
        # an office / block / sector NUMBER in roman numerals stays one ('Business
        # Office XIX', 'Phase II'), never 'Xix'
        out.append(p.upper() if len(core) >= 2 and _ROMAN_RE.fullmatch(core.upper())
                   and prev.upper().strip(",.:;") in _ROMAN_AFTER else fix_word(p))
        prev = p
    return "".join(out)


_ROMAN_RE = re.compile(r"M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})")
_ROMAN_AFTER = frozenset(("OFFICE", "BLOCK", "SECTOR", "PHASE", "WARD", "UNIT", "FLOOR", "WING",
                          "DIVISION", "DIVN", "BRANCH", "ZONE", "STAGE", "PART", "SECTION", "SEC",
                          "LANE", "CELL", "GATE", "PLANT", "DO", "BO", "RO"))

# ── Annexure numbering ────────────────────────────────────────────────────────
# Citations are written by the narrative model as document NAMES (a model cannot
# be trusted to pick numbers, and it wrote the same file three different ways in
# one report). The name is converted to a number HERE, at render time, in the
# order the reader meets it — so the numbers always ascend down the page.
# Both renderers walk the report in the same order, so both produce the same
# numbering. Idempotent: a citation that is already a number is left alone.
_ANNEX_CITE_RE = re.compile(r"(Annexure\s*[:\-–—]\s*)((?:[^()\n]|\([^()\n]*\))+)")
_ANNEX_EXT_RE = re.compile(r"\.(pdf|docx?|xlsx?|jpe?g|png|tiff?|txt)$", re.I)


def _annex_key(label: str) -> str:
    """Normalise a citation label so the variants of one file collapse."""
    s = _ANNEX_EXT_RE.sub("", str(label or "").strip())
    # an upload-order prefix ("01-Intimation Mail") is not part of the name:
    # the same document cited with and without it is ONE annexure
    s = re.sub(r"^\s*\d{1,3}\s*[-_.)\s]\s*(?=[A-Za-z])", "", s)
    return re.sub(r"[^a-z0-9]+", "", s.lower())


class _AnnexNumberer:
    """Assigns Annexure numbers in first-seen (reading) order."""

    def __init__(self, known: Optional[List[str]] = None):
        self._n: Dict[str, int] = {}
        # File stems from provenance let "Adobe Scan" and "Adobe Scan 31 Jul
        # 2026 _1_" resolve to the same annexure instead of two numbers.
        self._known = [(_annex_key(k), k) for k in (known or []) if _annex_key(k)]

    def _resolve(self, label: str) -> str:
        k = _annex_key(label)
        if not k:
            return ""
        if k in self._n:
            return k
        # unique containment against a known file stem (either direction)
        hits = {kk for kk, _ in self._known if kk and (kk.startswith(k) or k.startswith(kk))}
        if len(hits) == 1:
            return hits.pop()
        return k

    def number_for(self, label: str) -> Optional[int]:
        k = self._resolve(label)
        if not k:
            return None
        if k not in self._n:
            self._n[k] = len(self._n) + 1
        return self._n[k]

    def rewrite(self, text: str) -> str:
        if not text or "nnexure" not in text:
            return text

        def _sub(m: "re.Match") -> str:
            head, body = m.group(1), m.group(2).strip()
            nums = []
            for part in body.split(";"):
                part = part.strip().strip(".,")
                if not part:
                    continue
                if part.isdigit():          # already numbered — keep as is
                    nums.append(int(part))
                    continue
                n = self.number_for(part)
                if n:
                    nums.append(n)
            if not nums:
                return m.group(0)
            # ascending, de-duplicated, inside a single citation. The client
            # sees the NUMBER only -- "(Annexure 3)", no colon, never a file or
            # document-type name (the register keeps the identity internally).
            uniq = sorted(dict.fromkeys(nums))
            return "Annexure " + ", ".join(str(n) for n in uniq)

        return _ANNEX_CITE_RE.sub(_sub, text)

    def register(self) -> List[Tuple[int, str]]:
        return sorted(((v, k) for k, v in self._n.items()))


def _annex_known_files(report: dict) -> List[str]:
    """Source filenames this report drew from (provenance 'repo:<file>')."""
    out: List[str] = []
    for v in (report.get("field_provenance") or {}).values():
        s = str((v or {}).get("source", "")) if isinstance(v, dict) else ""
        if s.lower().startswith("repo:"):
            fn = s[5:].strip()
            if fn and fn not in out:
                out.append(fn)
    return out


# Set per render so the shared text helpers can reach it without threading an
# argument through every call site. Both renderers assign it before drawing.
_ANNEX_NB = ContextVar('report_annex_numberer', default=None)


def _annex_apply(s: str) -> str:
    """Numbering runs BEFORE date normalisation — otherwise _norm_dates rewrites
    the date inside a filename ('Adobe Scan 31 Jul 2026 _1_' -> '31-07-2026 1')
    and the same file no longer matches itself."""
    numberer = _ANNEX_NB.get()
    return numberer.rewrite(s) if numberer is not None else s


# A 20-digit policy number cannot be hyphenated or wrapped, so a justified
# paragraph that meets one stretches the PREVIOUS line to the full measure and
# prints "The  risk  was  covered  under" with word-wide gaps. Detecting the
# token and left-aligning that one paragraph removes the gaps without changing
# how every other paragraph is set.
_LONG_TOKEN_RE = re.compile(r"\S{16,}")


def _has_unbreakable_token(s: str, n: int = 16) -> bool:
    plain = re.sub(r"<[^>]+>", "", str(s or ""))
    return any(len(t) >= n for t in plain.split())


def _canonical_party_fields(report: dict) -> None:
    """Render backstop for a saved report: insured / insurer names end at
    their legal form (report_text.canonical_party). Idempotent."""
    raw = (report or {}).get("raw_fields")
    if isinstance(raw, dict):
        for k in ("insured", "insurer"):
            if raw.get(k):
                raw[k] = canonical_party(raw[k])


def _set_insured_name(report: dict) -> None:
    """Pin the insured's company name for _formal_openers (per render)."""
    raw = (report or {}).get("raw_fields") or {}
    nm = str(raw.get("insured", "") or "").split("\n")[0].strip()
    # the field often carries "Name, full postal address" — keep the name only
    nm = re.split(r",\s*(?=(?:plot|survey|village|near|opp|no\.?|\d))", nm, 1, re.I)[0]
    _INSURED_NAME.set(nm.strip().rstrip(".,"))


def _revalidate_location(report: dict) -> None:
    """Re-decide 'Is It Different Than Intended' at RENDER time.

    The stored value can be a stale "Yes — ..." from an older extraction, a
    field-cache entry or a user override, and it is the one line in the report
    that accuses the surveyor of surveying the wrong place. Recomputed here from
    the two addresses actually being printed, so a re-render corrects it."""
    raw = (report or {}).get("raw_fields") or {}
    place = _gc(raw.get("place_held_at", ""))
    risk = (_gc(raw.get("solar_risk_location", ""))
            or _gc(raw.get("wtg_location", ""))
            or _gc(raw.get("erection_project_location", ""))
            or _gc(raw.get("location_of_loss", "")))
    if not place or not risk:
        return
    try:
        from backend.rag.loc_match import location_match
    except Exception:
        return
    same, _score, why = location_match(place, risk)
    raw["is_different_than_intended"] = "No" if same else (
        f"Yes — the survey was held at {place}, whereas the risk location as "
        f"per the policy is {risk}; {why}.")
    # keep the rendered sections in step with the corrected value
    for rows in ((report.get("sections") or {}).values()
                 if isinstance(report.get("sections"), dict)
                 else [s.get("rows", []) for s in (report.get("sections") or [])]):
        for r in rows or []:
            if isinstance(r, dict) and r.get("key") == "is_different_than_intended":
                r["value"] = raw["is_different_than_intended"]


def _reconcile_report_measurements(report: dict) -> None:
    """One value per measured fact across the whole report, at RENDER time.

    Each narrative section was written by its own model call, so the same
    measurement comes back rounded differently ("supply completion 40%" in the
    occurrence sections, "10 to 15%" in the project paragraph). Generation-time
    reconciliation only covers the sections regenerated in that run; this pass
    catches the cached ones too, and runs again on every re-render."""
    raw = (report or {}).get("raw_fields") or {}
    try:
        from backend.rag.repo_narrative import reconcile_measurements, _NARRATIVE_SPEC
    except Exception:
        return
    keys = [k for k, *_ in _NARRATIVE_SPEC] + ["project_description",
                                               "nature_extent_of_damage"]
    pool = {k: raw[k] for k in dict.fromkeys(keys)
            if isinstance(raw.get(k), str) and raw.get(k) and k != "fire_semantic"}
    if not pool:
        return
    pool, notes = reconcile_measurements(pool)
    if not notes:
        return
    raw.update(pool)
    obs = (report or {}).get("observations") or {}
    for k in obs:
        if k in pool:
            obs[k] = pool[k]
    for rows in ((report.get("sections") or {}).values()
                 if isinstance(report.get("sections"), dict)
                 else [s.get("rows", []) for s in (report.get("sections") or [])]):
        for r in rows or []:
            if isinstance(r, dict) and r.get("key") in pool:
                r["value"] = pool[r["key"]]
    log.info("render-time measurement reconciliation: %s", "; ".join(notes[:8]))


# 42 — GLOBAL RULE: no bold anywhere in a report VALUE. The one exception is
# the Regarding line's "<Policy Name> Policy Number <no.>", which is composed in
# _compose_regarding_v2 and rendered by its own code path (it never passes
# through _decorate / _write_rich). Structural chrome — section header bars,
# the field label column, the report title, "Ref:"/"Date:" and the signature
# block — is layout, not value text, and is untouched.
_B_TAG_RE = re.compile(r"</?b>", re.I)


def _debold(s: str) -> str:
    """Strip inline <b> markup from a value. Bold-carried MEANING (policy
    headings, spec headings) is already expressed by structure/indent by the
    time this runs, so only the visual weight is dropped."""
    return _B_TAG_RE.sub("", str(s or ""))


def _decorate(text: str, rich: bool = False) -> str:
    """XML-escape a value for ReportLab Paragraph.

    `rich` is kept in the signature (many call sites pass it) but no longer
    bolds figures/dates/annexures — see _debold. Nothing is bolded here.
    """
    s = _formal_openers(_norm_dates(_annex_apply(_ANNEX_TAG_RE.sub("", str(text or "")))))
    return _dev_font_wrap(_debold(s))

# ═══ LAYOUT v2 (client format) — shared composers used by PDF and DOCX ═══
# 37 — the loss sentence ends at the loss. A trailing address block ("... at
# the insured premises situated at <60+ characters>") is location context and
# is re-stated in one short line of its own.
_PREMISES_TAIL_RE = re.compile(
    r"[,;]?\s*(?:at|in|on)\s+(?:the\s+)?(?:insured'?s?\s+)?"
    r"(?:premises|site|plant|works|factory|location)\b[^.]{40,}\.?\s*$", re.I)


_REG_SPEC_TAIL_RE = re.compile(r"\s*(?:[–—-]|:)\s.*$", re.S)


def _reg_item_summary(raw) -> str:
    """Short damaged-item summary for the Regarding line, or "" when the case
    data does not support one. Deterministic, no model call, nothing invented:
    the first line of the extracted affected-item name, with any trailing
    specification detail ("Cables — Qty 100 m") dropped."""
    v = _gc(raw.get("affected_item_name", "") or "")
    v = v.split(chr(10))[0].strip()
    if "apolog" in v.lower() or is_cause_phrase(v, _gc(raw.get("cause_of_loss_short", ""))):
        v = ""                      # a cause ("Due to flood.") is never the property
    v = _REG_SPEC_TAIL_RE.sub("", v).strip(" ,;.")
    return _smart_caps(v) if v else _reg_property_category(raw)


_CATEGORY_ADJ_RE = re.compile(r"^(?:damaged|affected|lost|stolen|burnt|wet)\s+", re.I)


def _reg_property_category(raw) -> str:
    """The affected property's ONE category from the items table ('Damaged Stock'
    -> 'stock'), or "" when the rows carry none or several."""
    from backend.rag import affected_items as _AI
    return _rows_category(_AI.rows_from_json(raw.get(_AI.ROWS_KEY)))


def _rows_category(rows) -> str:
    cats = {_CATEGORY_ADJ_RE.sub("", " ".join(str(r.get("category") or "").split())).strip().lower()
            for r in rows or []}
    cats.discard("")
    return cats.pop() if len(cats) == 1 else ""


# Which figure the Regarding line quotes.
#
# An INITIAL ESTIMATE and a later CLAIM BILL are two different business values
# and neither may overwrite the other. They are extracted into two separate
# fields and both keep their own value and their own row:
#   md_intimated_loss  — what the loss was estimated/intimated to be
#   claim_bill_amount  — what a document identifies as the amount CLAIMED
# Regarding quotes the CURRENT claimed amount, so the claim bill wins when one
# is supported and the estimate is quoted when it is the only figure there is.
# Nothing here is inferred from recency: a later document supplies a claim bill
# only when it labels the figure as claimed (see doc_repo.claim_bill_amount).
# `insured_claim` sits between them because it is the surveyor-visible claim
# text, which a manual edit can correct; it is itself composed from whichever
# of the two figures is supported.
_CLAIM_AMOUNT_KEYS = ("claim_bill_amount", "insured_claim", "md_intimated_loss")

_AMT_RE = re.compile(r"\d[\d,]{2,}(?:\.\d+)?")


def _authoritative_claim_amount(raw) -> str:
    """The claim figure the report should quote, or "" when none is supported."""
    for k in _CLAIM_AMOUNT_KEYS:
        v = _gc(raw.get(k, "") or "").split(chr(10))[0].strip()
        if not v:
            continue
        m = _AMT_RE.search(v)
        if m:
            return fmt_money(m.group(0))
    return ""


def _group_inr(n: str) -> str:
    """Indian digit grouping for a bare number. A figure that already carries
    separators is left exactly as the document wrote it."""
    s = str(n or "")
    if "," in s:
        return s
    head, _, frac = s.partition(".")
    if not head.isdigit() or len(head) <= 3:
        return s
    last3, rest = head[-3:], head[:-3]
    parts = []
    while len(rest) > 2:
        parts.insert(0, rest[-2:])
        rest = rest[:-2]
    if rest:
        parts.insert(0, rest)
    out = ",".join(parts + [last3])
    return out + ("." + frac if frac else "")


# The concise damage/incident phrase for the Regarding line. Taken from the
# short cause line the JIR states, else the first sentence of the extracted
# cause narrative. Never composed, never inferred — if nothing supports one,
# the sentence simply does not carry it.
_REG_INCIDENT_KEYS = ("cause_of_loss_short", "cause_of_loss",
                      "nature_of_loss", "peril")
_REG_MAX_INCIDENT = 140
# The cause narrative usually opens by recounting the survey ("During the
# course of our survey, we assessed that ..."). That is how we came to know the
# cause, not the cause; the cause itself follows one of these connectives.
_REG_CAUSE_LEAD_RE = re.compile(
    r"\b(?:attributable to|due to|owing to|on account of|caused by|"
    r"as a result of|resulting from|arising out of)\s+", re.I)
# An opener that means the sentence is about US, not about the event.
_REG_NARR_OPEN_RE = re.compile(
    r"^\s*(?:during\b|we\b|our\b|on (?:our )?(?:inspection|visit|arrival)\b|"
    r"upon\b|it (?:was|is)\b|as per\b|the (?:insured|surveyor) (?:stated|"
    r"informed|reported)\b)", re.I)


def _reg_incident_summary(raw) -> str:
    for k in _REG_INCIDENT_KEYS:
        v = _gc(raw.get(k, "") or "").strip()
        if not v:
            continue
        v = re.sub(r"^\s*[➤•◦*-]\s*", "", v.split(chr(10))[0]).strip()
        v = re.split(r"(?<=[a-z0-9])\.\s", v)[0].strip().rstrip(".,;")
        v = _drop_coords(v)
        if _REG_NARR_OPEN_RE.match(v):
            # Keep only the clause that names the cause; if the sentence never
            # states one, this key cannot supply the phrase.
            m = _REG_CAUSE_LEAD_RE.search(v)
            if not m:
                continue
            v = v[m.end():].strip().rstrip(".,;")
        v = cause_core(v)              # "Due to flood" -> "flood": never "due to due to"
        if is_shouting(v):
            v = v.lower()
        if len(v) < 4 or len(v) > _REG_MAX_INCIDENT:
            continue
        return v[0].lower() + v[1:] if v[:1].isupper() and " " in v else v
    return ""


def _compose_regarding_v2(raw, base_text):
    """Regarding is a short identification block (42/43), not a narrative.

    "This subject claim pertains to loss/damage to {item} valued at {amount},
    which reportedly sustained damage due to {incident}, on {date of loss}.
    This risk was covered under {Policy Name} Policy Number {Policy Number}."

    Built entirely from already-extracted fields — no model runs at render
    time. Deliberately excluded: the Location of Loss, the insured's address
    and the policy risk-location block. Every clause is optional and is emitted
    only when the case data supports it, so nothing here can invent a figure or
    a cause. `base_text` is accepted for signature compatibility and unused: it
    is the long narrative form this contract replaces.

    The ONLY bold in the whole report lives here: the policy name and number.
    """
    item = _reg_item_summary(raw)
    amount = _authoritative_claim_amount(raw)
    incident = _reg_incident_summary(raw)
    dol = _gc(raw.get("date_of_loss", "")).split(chr(10))[0].strip().rstrip(".,")
    # the CONTRACT's own printed product where the case carries the contract
    # (policy_particulars.report_policy_type), else the case record's
    from backend.rag import policy_particulars as _ppm
    ptype = _smart_caps(_gc(_ppm.report_policy_type(
        raw, _ppm.loads(raw.get(_ppm.PARTICULARS_KEY)))), True).strip().rstrip(".,")
    pol_no = _gc(raw.get("policy_no", "")).split(chr(10))[0].strip().rstrip(".,")

    lead = "This subject claim pertains to loss/damage"
    if item:
        lead += f" to {item}"
    if amount:
        lead += f" valued at {amount}"
    if incident:
        lead += f", which reportedly sustained damage due to {incident}"
    if dol:
        lead += f", on {dol}"
    t = lead + "."

    if ptype or pol_no:
        # The policy is named by ITS OWN name, as the policy document prints it
        # (type_of_policy — "Burglary Insurance Policy", "Industrial All Risk
        # Insurance Policy", ...). Never a generic stand-in, never the report
        # type and never the project type. With no name extracted the sentence
        # carries the number alone rather than inventing one.
        if ptype and pol_no:
            _bold = f"{ptype} and Policy Number {pol_no}"
        elif ptype:
            _bold = ptype
        else:
            _bold = f"Policy Number {pol_no}"
        t += f" The risk was covered under <b>{_bold}</b>."
    return _norm_dates(_drop_coords(t))


def _compose_page1_brief(raw, report_type="ILA"):
    """Page-1 short survey paragraph: standard opener + AI continuation."""
    opener = ("During the course of our investigation, we examined the loss "
              "location, ")
    ai = _gc(raw.get("page1_survey_brief", ""))
    ai = re.sub(r"^during the course of our investigation[,\s]*we examined "
                r"the loss location[,\s]*", "", ai, flags=re.I).strip()
    if not ai:
        ai = _gc(raw.get("cause_of_loss", "") or
                 raw.get("nature_extent_of_damage", ""))
        ai = re.sub(r"^during the course of our survey[,\s]*", "", ai, flags=re.I)
        ai = ai[:450].strip()
    if ai and ai[0].isupper() and " " in ai:
        ai = ai[0].lower() + ai[1:]
    out = opener + (ai if ai else "verified the reported loss and the "
                    "supporting documents made available by the Insured.")
    if (report_type or "ILA").upper() == "FSR":
        out = _fsr_scrub(out)
    return out

def _compose_preamble_paras(raw, report_type="ILA"):
    """Spec preamble = EXACTLY 2 short paragraphs:
    P1 — formal certification built from exact fields (insurer, survey date,
    place of loss, reported loss date).
    P2 — AI context paragraph, closed by the standard submission line, which
    differs by report type (ILA: 'Interim Loss Advice' / FSR: 'Final Survey
    Report'). The closing line is added HERE so cached narratives generated
    for one report type render correctly in the other."""
    _fsr = (report_type or "ILA").upper() == "FSR"
    insurer_name = _strip_ms(
        _smart_caps(_gc(raw.get("insurer", "")))).split("\n")[0].strip().rstrip(".,")
    loc = clean_address(_smart_caps(_gc(raw.get("location_of_loss", "")))).replace("\n", ", ").strip().rstrip(".,")
    dos = _gc(raw.get("date_of_survey", "") or raw.get("date_of_appointment", ""))
    dol = _gc(raw.get("date_of_loss", ""))
    p1 = "This is to certify that, as per instruction received from "
    p1 += insurer_name if insurer_name else "the underwriters"
    if dos:
        p1 += f", on {dos}"
    p1 += " we held a survey"
    if loc:
        p1 += f" at the loss location at {loc}"
    p1 += " in respect of the reported loss"
    if dol:
        p1 += f" stated to have occurred on {dol}"
    p1 += "."
    # P2 — AI context. Legacy cached narratives start mid-sentence after the
    # old discussion opener; re-attach it there so grammar survives. New
    # narratives (spec prompt) are standalone paragraphs.
    std2 = ("During our inspection, we held detailed discussions with the "
            "representatives of the Insured")
    # 35.10: the Preamble is report context, not a project description. Plant
    # capacity / configuration sentences belong to About the Insured; drop them
    # here (whole sentences, same scrubber the About section uses) so a cached
    # narrative written before the prompt rule prints correctly too.
    ai = _drop_coords(_about_scrub(_gc(raw.get("preamble", "")))).strip()
    ai = re.sub(rf"^{re.escape(std2)}[,\s]*", "", ai, flags=re.I).strip()
    ai = re.sub(r"\s*\n+\s*", " ", ai).strip()   # flatten to ONE paragraph
    if ai:
        if ai[:4].lower() in ("and ", "and,"):
            ai = std2 + " " + ai
        elif ai[0].islower():
            ai = std2 + ", " + ai
    else:
        from backend.rag.repo_fill import loss_kind, NON_PHYSICAL_LOSS
        ai = (std2 + (" and examined the affected property, records and supporting documents."
                      if loss_kind(raw) != NON_PHYSICAL_LOSS else
                      " and examined the records and supporting documents made available."))
    # drop any submission line the AI wrote — the standard one is re-added
    ai = re.sub(r"[^.!?\n]*we\s+here-?below\s+present[^.!?\n]*[.!?]?\s*$",
                "", ai, flags=re.I).strip()
    ai = re.sub(r"[^.!?\n]*submit(?:ting|ted)?\s+(?:this|the\s+same)\s+"
                r"(?:as|report)[^.!?\n]*[.!?]?\s*$", "", ai, flags=re.I).strip()
    if _fsr:
        ai = _fsr_scrub(ai)
    if ai and not ai.rstrip().endswith((".", "!", "?")):
        ai = ai.rstrip() + "."
    closing = ("Based on the survey carried out by us and verification of the "
               "documents submitted, we here-below present our "
               + ("Final Survey Report." if _fsr else
                  "Immediate Loss Advice Report."))
    p2 = (ai + " " + closing).strip()
    return [p1, p2]

_V2_SECTION_ORDER = ["3. INSURED DETAILS", "4. POLICY PARTICULARS",
                     "5. APPOINTMENT DETAIL", "6. LOSS DETAILS",
                     "7. PROJECT DETAILS", "7. SHIPMENT PARTICULARS", "8. DETAIL ABOUT THE SECURITY",
                     "9. SURVEY PARTICULARS"]
_V2_PREAMBLE = "1. PREAMBLE"
_V2_ABOUT    = "2. ABOUT THE INSURED"
_V2_OBS      = "10. OCCURRENCE OF LOSS & OBSERVATIONS"

def _schema_field_labels(*section_consts):
    """[(key, label)] for the given report_schema sections.

    Derived from the schema itself, so the renderer's fallback list cannot
    drift from the field definitions and no field name is duplicated here by
    hand. Project fields are unioned across every sub-type: a Solar case simply
    has no wtg_/erection_ values, and row() drops a blank key.
    """
    out, seen = [], set()
    for const in section_consts:
        for fd in const or []:
            if fd.key not in seen:
                seen.add(fd.key)
                out.append((fd.key, fd.label))
    return out


try:
    from backend.rag import report_schema as _RS
    _PROJECT_FIELD_LABELS = _schema_field_labels(
        _RS.SECTION_PROJECT_SOLAR, _RS.SECTION_PROJECT_WTG,
        _RS.SECTION_PROJECT_ERECTION)
    _SECURITY_FIELD_LABELS = _schema_field_labels(_RS.SECTION_SECURITY)
    _SURVEY_FIELD_LABELS = _schema_field_labels(_RS.SECTION_SURVEY)
    _LIABILITY_FIELD_LABELS = _schema_field_labels(_RS.SECTION_LIABILITY)
    _REMARKS_FIELD_LABELS = _schema_field_labels(_RS.SECTION_REMARKS)
except Exception as _e:                                          # pragma: no cover
    log.warning("schema field labels unavailable: %s", _e)
    _PROJECT_FIELD_LABELS = _SECURITY_FIELD_LABELS = []
    _SURVEY_FIELD_LABELS = _LIABILITY_FIELD_LABELS = []
    _REMARKS_FIELD_LABELS = []


def _sec_key_norm(name):
    """Normalize a section name so the browser's numbering/plural variants
    (e.g. '1. INSURED DETAIL') match the report's ('3. INSURED DETAILS').
    Strips the leading number, non-alphanumerics, and trailing plural 'S'."""
    n = re.sub(r"^\s*\d+\.?\s*", "", str(name or "")).upper()
    n = re.sub(r"[^A-Z0-9]", "", n)
    return n.rstrip("S")

def _norm_map(d):
    """Return {normalized_section_name: value} from a {section_name: value} dict,
    so custom_fields / deleted_fields can be looked up regardless of the exact
    number/label the browser used."""
    out = {}
    for k, v in (d or {}).items():
        out[_sec_key_norm(k)] = v
    return out

# Set only by the features-JSON writer (see _write_features_json): keeps blank
# fields in the layout so they can be recorded as "EMPTY".
_V2_KEEP_EMPTY = ContextVar('report_keep_empty', default=False)


def _v2_regroup(all_secs, raw, report_type):
    """Re-arrange existing extracted rows into the client layout. Extraction,
    values and nested tables are reused untouched — only grouping changes."""
    idx = {}
    for _rows in (all_secs or {}).values():
        for r in _rows or []:
            k = (r or {}).get("key")
            if k and k not in idx:
                idx[k] = r

    _is_fsr_rg = (report_type or "").upper() == "FSR"

    def row(k, label=None, value=None):
        base = idx.get(k)
        r = dict(base) if base else {"label": label or k, "value": "",
                                     "key": k, "nested_table": None}
        if label:
            r["label"] = label
        v = value if value is not None else (r.get("value") or _gc(raw.get(k, "")))
        if _is_fsr_rg and isinstance(v, str):
            v = _fsr_scrub(v)
        # Phase 15: the policy name lists are the other unbounded block in an
        # ILA (one case ran 94 add-on covers). Budgeted here, so both renderers
        # and every re-render see the same trimmed list plus its count.
        r["value"] = v          # value rules run in one pass at the end
        if not (str(v).strip() or r.get("nested_table")):
            # the features JSON records blank fields as EMPTY, the renderers
            # skip them — same layout builder, one flag
            return r if _V2_KEEP_EMPTY.get() else None
        return r

    def sec_like(name_part):
        for nm, rws in (all_secs or {}).items():
            if name_part in nm:
                return rws or []
        return []

    out = {}
    s3 = [x for x in (row("insured", "Insured"), row("insurer", "Insurer"),
                      row("insured_claim", "Insured's Claim")) if x]
    if s3:
        out["3. INSURED DETAILS"] = s3

    pol = list(sec_like("POLICY PARTICULARS"))
    if not pol:
        pol = [x for x in (
            row("policy_no", "Policy No."), row("type_of_policy", "Type of Policy"),
            row("policy_period", "Policy Period"), row("sum_insured_table", "Sum Insured"),
            row("policy_excess", "Policy Excess"), row("policy_clauses", "Clauses"),
            row("policy_warranties", "Warranties"), row("policy_conditions", "Conditions"),
            row("policy_exclusions", "Exclusions"),
            row("policy_addon_covers", "Covers / Add-on Covers")) if x]
    # Sum Insured is ONE nested table, never a run of flat "Sum Insured — X"
    # rows. Doing the collapse here (and not only in the section builder) means
    # re-renders of already-saved reports get the table too — the saved JSON
    # carries the sections exactly as they were built at generation time.
    if pol:
        _si_flat = [i for i, r in enumerate(pol)
                    if str((r or {}).get("key", "")).startswith("si_ai_row_")]
        _has_si_tbl = any(str((r or {}).get("key", "")) == "sum_insured_table"
                          and (r or {}).get("nested_table") for r in pol)
        if _normalize_si_rows(raw) and not _has_si_tbl:
            si_row = {"label": "Sum Insured", "value": "",
                      "key": "sum_insured_table",
                      "nested_table": [list(_SI_HEADER)]}
            at = _si_flat[0] if _si_flat else None
            pol = [r for i, r in enumerate(pol) if i not in set(_si_flat)]
            if at is None:
                # No flat rows to replace: sit right after Policy Period.
                _after = [i for i, r in enumerate(pol)
                          if str((r or {}).get("key", "")) == "policy_period"]
                at = (_after[0] + 1) if _after else len(pol)
            else:
                at = min(at, len(pol))
            pol.insert(at, si_row)
        elif _si_flat:
            pol = [r for i, r in enumerate(pol) if i not in set(_si_flat)]

        # Applicable Limits / Sub-limits (POLICY_ENGINE=v2 only): a report saved
        # without the row still gets it from the field; right after the SI table.
        _al_txt = _applicable_limits_text(raw.get("policy_applicable_limits"))
        if _al_txt and not any(str((r or {}).get("key", "")) == "policy_applicable_limits" for r in pol):
            _at = [i for i, r in enumerate(pol) if str((r or {}).get("key", "")) == "sum_insured_table"]
            pol.insert(_at[0] + 1 if _at else len(pol),
                       {"label": "Applicable Limits / Sub-limits", "value": _al_txt,
                        "key": "policy_applicable_limits", "nested_table": None})

        # Co-Insurance: same treatment. A report generated before co-insurance
        # was extracted for its report type has no row for it in the saved
        # sections, so build it here from the field whenever one exists.
        if not any(str((r or {}).get("key", "")) == "co_insurance_rows" for r in pol):
            _coi_rows = _coi_table_from_field(raw.get("co_insurance_rows"))
            if _coi_rows:
                pol.append({"label": "Co-Insurance Details", "value": "",
                            "key": "co_insurance_rows", "nested_table": _coi_rows})
    if pol:
        out["4. POLICY PARTICULARS"] = pol

    s5 = [x for x in (row("appointed_by", "Appointed By",
                          _vide(_gc(raw.get("appointed_by", "")))),
                      row("date_of_appointment", "Date of Appointment")) if x]
    if s5:
        out["5. APPOINTMENT DETAIL"] = s5

    # Loss Details: ILA prints item names + specification only (the narrative
    # half goes to Section 8, see _desc_narrative); an FSR prints Name +
    # Description + Specification, so the narrative stays here instead.
    spec_val = _compose_affected_items(raw, _is_fsr_rg)
    # The items print as a FULL-WIDTH table (affected_items.py): the Builder's
    # table when it sent one, else the canonical item text (name + specification;
    # an FSR's description of the loss stays a row of its own above the table).
    from backend.rag import affected_items as _AI
    _aff_rows = (_AI.rows_from_json(raw.get(_AI.ROWS_KEY))
                 or _AI.rows_from_text(_compose_affected_items(raw, False),
                                       lambda ln: bool(_SPEC_HDR_LINE_RE.match(ln))))
    _aff_desc = _desc_narrative_fsr(raw) if _is_fsr_rg else ""
    _aff_row = None
    if _aff_rows:
        _aff_row = row("affected_items_specification", "Affected Items Name and Specification",
                       _AI.rows_to_text(_aff_rows))
        if _aff_row:
            _aff_row["items_table"] = _AI.table(_aff_rows)
    elif spec_val:
        _aff_row = row("affected_items_specification",
                       "Affected Items Name and Specification", spec_val)
        if _aff_row:
            _aff_row.pop("items_table", None)
    # Each amount role in its own labelled row, never one role standing in for
    # another: the initial estimate, the repair estimate, the formal claim (and,
    # for an FSR that prints no Policy Liability section, the intimated loss).
    s6 = [x for x in (row("date_of_loss", "Date of Loss"),
                      row("initial_estimate", "Initial estimate (documentary)"),
                      row("repair_estimate", "Repairer's estimate (documentary)"),
                      row("claim_bill_amount", "Formal claim amount (documentary)"),
                      (row("md_intimated_loss", "Intimated loss (documentary)")
                       if str(report_type or "").upper() == "FSR" else None),
                      row("location_of_loss", "Location of Loss"),
                      (row("affected_items_description", "Description of Loss", _aff_desc)
                       if _aff_desc and _aff_rows else None),
                      _aff_row) if x]
    if s6:
        out["6. LOSS DETAILS"] = s6

    def sec_or_fields(name_part, fallback):
        """A section's rows, from the saved sections OR straight from `raw`.

        Sections 3-6 above already fall back to row() when the incoming
        sections do not carry them; 7, 8, 9 and the two ILA tails did not, so a
        report whose sections block was built without them printed NOTHING for
        those fields even though the fields were populated. That asymmetry is
        why Place Held At, the security details and the project fields could be
        extracted, be present in the report data, and still not appear. The
        fallback is field-keyed (never case- or insurer-keyed), so it holds for
        every case; row() drops a key whose value is blank, so an absent value
        still prints nothing.
        """
        rows = [r for r in sec_like(name_part) if r]
        if rows:
            return rows
        return [x for x in (row(k, lbl) for k, lbl in fallback) if x]

    proj = [r for r in sec_or_fields("PROJECT DETAILS", _PROJECT_FIELD_LABELS)
            if (r or {}).get("key") != "project_description"]
    if proj:
        out["7. PROJECT DETAILS"] = proj
    # A Marine cargo report prints its SHIPMENT PARTICULARS where an Engineering
    # report prints the project, and no security section: no project or guard
    # fact is ever asked of a cargo case (report_schema.ILA_MARINE).
    shipment = sec_like('SHIPMENT PARTICULARS')
    if shipment:
        out.pop('7. PROJECT DETAILS', None)
        out['7. SHIPMENT PARTICULARS'] = shipment

    # Security section — placed BEFORE Survey Particulars. Data is reused from
    # the schema-built "DETAIL ABOUT THE SECURITY" section (matched by substring,
    # so it works for both the ILA "5." and FSR "6." schema numbering).
    secu = [] if shipment else sec_or_fields("DETAIL ABOUT THE SECURITY", _SECURITY_FIELD_LABELS)
    if secu:
        out["8. DETAIL ABOUT THE SECURITY"] = secu

    surv = sec_or_fields("SURVEY PARTICULARS", _SURVEY_FIELD_LABELS)
    if surv:
        out["9. SURVEY PARTICULARS"] = surv

    tails = []
    if (report_type or "").upper() != "FSR":
        li = sec_or_fields("POLICY LIABILITY", _LIABILITY_FIELD_LABELS)
        if li:
            tails.append(("11. POLICY LIABILITY", li))
        rm = sec_or_fields("REMARKS", _REMARKS_FIELD_LABELS)
        if rm:
            tails.append(("12. REMARKS", rm))

    # Value rules that must hold WHEREVER a row came from. row() only sees rows
    # this function builds itself; a saved report brings its sections with it
    # (sec_like), so a rule applied only in row() silently skips every
    # re-render. One pass over everything, at the end.
    def _fix_rows(rows):
        for _r in rows or []:
            _k = str((_r or {}).get("key", ""))
            _v = (_r or {}).get("value", "")
            if not isinstance(_v, str) or not _v:
                continue
            if _k in _POLICY_LIST_KEYS or _k == "policy_excess":
                # 35.15: a saved report may still carry the old overflow line
                # ("➤ … and 19 more as per the policy schedule"). It is a count
                # standing in for real values — drop the line, keep the rest.
                _v = "\n".join(_ln for _ln in _v.split("\n")
                               if not _SI_OVERFLOW_RE.search(_ln))
                _v = _policy_headings(_v)
                if _k == "policy_addon_covers":
                    # 42 -- the Covers / Add-on Covers list is cover NAMES
                    # only. Render-time, so saved reports built before this
                    # rule print the same way. Clause detail keeps its home in
                    # the policy structure and the review dropdown.
                    from backend.rag.repo_fill import _cover_name_only
                    _v = chr(10).join(
                        (_ln[:2] + _cover_name_only(_ln[2:])
                         if _ln[:1] in ("➤", "•") else _cover_name_only(_ln))
                        for _ln in _v.split(chr(10)))
            if _k in _EXCESS_KEYS:
                _v = _excess_sentence_case(_v)
            if _k == "insured":
                _v = _party_caps(canonical_party(_v))   # the name ends at its legal form
            if _k == "insurer":
                _v = _addr_only(_strip_ms(_party_caps(canonical_party(_v))))   # 35.7 address only
            if _k == "date_of_survey":
                _v = survey_date_display(_v)
            if _k in _SECURITY_KEYS:
                _v = _sec_wording(_v)
            if _k in _LOC_KEYS:
                # Render-time so a saved report is filtered too (30.10). The
                # raw field keeps every extracted location.
                _v = _relevant_risk_locations(_v, _gc(raw.get("location_of_loss", "")))
            if _k in _ADDRESS_KEYS:
                _v = clean_address(_v)           # '-,' / ',,' artefacts, never content
            _v = _vary_we(_drop_bi_placeholder(_v))
            if _k == "preliminary_reserve" and _v.strip().upper() in (
                    "AWAITED", "N/A", "NA", "NONE", "-"):
                _v = USER_FILL_PLACEHOLDER
            _r["value"] = _v
        return rows

    for _rows in out.values():
        _fix_rows(_rows)
    for _sn, _rows in tails:
        _fix_rows(_rows)
    return out, tails


# ── Features JSON — the report as data ───────────────────────────────────────
# One file per CASE (not per report type), holding exactly the fields the ILA /
# FSR prints, numbered the way the reader sees them ("10.1 Incident in Brief").
# A blank field is recorded as "EMPTY" rather than dropped, so it is obvious
# what the extraction did not find. The ILA hides the affected-items
# Description; it is still stored here, because the FSR will need it.
_FEATURES_EMPTY = "EMPTY"


def _case_ref(report: dict, raw: Optional[dict] = None, default: str = "") -> str:
    """The case reference a report prints and is filed under: the Builder's header
    edit, else the CASE RECORD's reference (ref_no, the job number), else one a
    document prints (akg_ref). A document's reference is read by OCR from a
    handwritten form (one digit misread) and never outranks the case record's."""
    raw = (report.get("raw_fields") or {}) if raw is None else raw
    hdr = report.get("header_overrides") or raw.get("_header_overrides") or {}
    if isinstance(hdr, str):
        try:
            hdr = json.loads(hdr) or {}
        except ValueError:
            hdr = {}
    hdr = hdr if isinstance(hdr, dict) else {}
    # report["ref_no"] is the insurer's CLAIM number (_build_report): a last resort only
    return _gc(hdr.get("ref_no") or raw.get("ref_no") or raw.get("akg_ref")
               or report.get("ref_no") or default).strip()


def _case_slug(report: dict) -> str:
    """AKG/DL/26-27/02569 -> AKG_26-27_02569 (report-type independent)."""
    ref = _case_ref(report)
    m = re.search(r"(\d{2}-\d{2})[/\\](\d{3,6})", ref)
    if m:
        return f"AKG_{m.group(1)}_{m.group(2).zfill(5)}"
    return re.sub(r"[^A-Za-z0-9_-]+", "_", ref).strip("_") or "CASE"


def _obs_features(report: dict, raw: dict, is_fsr: bool) -> List[Tuple[str, str]]:
    """Occurrence-section fields exactly as the renderers assemble them —
    same builder, so the features JSON always matches what was printed."""
    blocks = [(lbl or "Occurrence of Loss and Observation", v)
              for lbl, v in _obs_blocks(report, raw, is_fsr)]
    return blocks + [("Provision Amount", _gc(raw.get("provision_amount", "")))]


_OCC_LABELS = [
    ("incident_in_brief",        "Incident In Brief"),
    ("cause_of_loss",            "Cause of Loss"),
    ("nature_extent_of_damage",  "Nature and Extent of Damage/Loss"),
    ("observation_and_findings", "Observation and Findings"),
]

_BULLET_LEAD_RE = re.compile(r"^\s*[•\-\*►➤◦]\s*")


def _as_bullets(v):
    """Narrative text -> bullet lines, markers stripped, blanks dropped."""
    if not v:
        return []
    s = str(v)
    # AI output sometimes runs several bullets together on one line
    if _multi_items(s):
        s = re.sub(r"(?<!^)(?<!\n)\s*[➤•]\s*", "\n• ", s)
    out = []
    for ln in s.split("\n"):
        ln = _BULLET_LEAD_RE.sub("", ln).strip()
        if ln:
            out.append(ln)
    return out


def _merge_occurrence(parts):
    """The four occurrence narratives as ONE bullet list, in reading order.

    Deterministic — no AI. Incident, then cause, then damage, then what the
    survey found, which is the order an ILA reads in. Exact duplicate lines are
    dropped: the same sentence often appears in two of the four fields.
    """
    seen, lines = set(), []
    for part in parts:
        for ln in _as_bullets(part):
            k = re.sub(r"\W+", " ", ln.lower()).strip()
            if not k or k in seen:
                continue
            seen.add(k)
            lines.append("➤ " + ln)
    return "\n".join(lines)


# 42 — ILA-only intimation-delay rule. The insured should intimate the
# loss within 14 days; beyond that the ILA carries ONE extra deterministic
# point. No model is involved: the number of days is a calendar-date
# subtraction, and a missing / ambiguous / unparseable date produces NO point
# rather than a guess. The authoritative pair is the website API's
# `dateLoss` -> date_of_loss and `intimationDate` -> date_of_intimation
# (case_api._map_summary_to_fields writes both). `intimation_date` (doc_repo)
# and `date_of_appointment` (the legacy internal name of the SAME API
# `intimationDate`) are fallbacks for cases carrying no API intimation date.
_INTIMATION_KEYS = ("date_of_intimation", "intimation_date", "date_of_appointment")
_DELAY_LIMIT_DAYS = 14


def _one_date(raw, *keys):
    """The single unambiguous date behind these keys, else None. Two different
    dates in the value (a range) is ambiguous and yields None."""
    for k in keys:
        v = _gc(raw.get(k, "") or "")
        if not str(v).strip():
            continue
        found = set(_dates_in(v))
        if len(found) == 1:
            return found.pop()
        if found:
            return None      # ambiguous — never pick one
    return None


def _intimation_delay_note(raw) -> str:
    """The ILA 'Delay in Intimation' point, or "" when the rule does not fire.

    Fires only when BOTH dates parse to exactly one calendar date each and the
    gap is strictly greater than 14 days. Exactly 14 days is not a delay.
    """
    dol = _one_date(raw, "date_of_loss")
    dint = _one_date(raw, *_INTIMATION_KEYS)
    if not dol or not dint:
        return ""
    days = (dint - dol).days
    if days <= _DELAY_LIMIT_DAYS:
        return ""
    return (f"Delay in Intimation — Insured intimated us on "
            f"{dint.strftime('%d-%m-%Y')} and loss happened on "
            f"{dol.strftime('%d-%m-%Y')}, so total of {days} days of delay happened.")


# ── The FINAL ILA occurrence asset ───────────────────────────────────────────
# "Occurrence of Loss & Observation" is not the model's answer: it is the
# model's bullets PLUS the deterministic composition the house format requires
# — the loss narrative that moved out of the Loss Details cell, the section's
# bullet ceiling, and the intimation-delay point computed from the recorded
# dates. That composition used to run inside the renderer, so the text the
# Report Builder loaded was not the text the PDF printed and the surveyor could
# neither see nor edit the difference.
#
# It now runs ONCE, at report-data assembly, and the result IS the asset. The
# marker below says so; a renderer that sees it prints the asset verbatim.
ILA_FINAL_MARK = "_ila_occurrence_final"


def compose_ila_occurrence(raw: dict) -> str:
    """The FINAL ILA occurrence text, from the stored bullets + `raw`.

    Deterministic, no model call, and IDEMPOTENT: composing an already-composed
    value returns it unchanged, so re-running the finaliser (a regenerate, a
    re-render, a Report Builder round trip) can never append the same point
    twice or lose one. Returns "" when there is nothing to compose.
    """
    base = _gc(raw.get("ila_occurrence", "") or "")
    if not str(base).strip():
        return ""
    bl = _as_bullets(base)

    # 1. the loss narrative that belongs in this section rather than in the
    #    Loss Details specification cell (_split_desc_narrative). Appended only
    #    when it is not already here — that is what makes this idempotent.
    def _norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ",
                      re.sub(r"</?b>", "", str(s or "")).lower()).strip()

    _have = {_norm(b) for b in bl}
    for extra in _as_bullets(_strip_annexure_cites(_desc_narrative(raw, False))):
        if _norm(extra) and _norm(extra) not in _have:
            bl.append(extra)
            _have.add(_norm(extra))

    # 2. NO deterministic ceiling: a cap here dropped supported material points
    #    (the model is guided to 3-7 / 8-10, repo_narrative._OBS_COUNT_RULE).
    #    The delay point is never the model's -- any it wrote is replaced.
    _delay = _intimation_delay_note(raw)
    bl = [b for b in bl if "delay in intimation" not in b.lower()]

    # 3. the deterministic intimation-delay point: > 14 calendar days only,
    #    computed from the recorded dates and never written by the model.
    if _delay:
        bl.append(_delay)
    return "\n".join(f"{BULLET} " + b for b in bl)


def finalise_ila_occurrence(fields: dict) -> dict:
    """Compose the ILA occurrence into `fields` and mark it FINAL.

    The one place the asset becomes final. Called when the Report Builder is
    handed the case's fields and again at report assembly (after the user's
    edits), and it is idempotent, so the second call confirms rather than
    changes. `fields` is mutated and returned.
    """
    if not str(fields.get("ila_occurrence") or "").strip():
        return fields
    composed = compose_ila_occurrence(fields)
    if composed:
        fields["ila_occurrence"] = composed
        fields[ILA_FINAL_MARK] = "1"
    return fields


def _obs_blocks(report: dict, raw: dict, is_fsr: bool) -> List[Tuple[str, str]]:
    """Occurrence-section blocks as (sub_label, value) — ONE builder for three
    consumers (PDF, DOCX, features JSON), so they cannot drift apart.

    An FSR keeps the four semantically separate sub-sections. An ILA prints the
    SAME four stored fields as a single unlabelled bullet list under
    "Occurrence of Loss & Observations": one extraction, two presentations.
    """
    obs = report.get("observations") or {}

    def val(key, *fallbacks):
        s = _gc(raw.get(key, "") or "")
        for fb in fallbacks:
            if not s:
                s = _gc(obs.get(fb, "") or "")
        s = _vary_we(_drop_bi_placeholder(_strip_annexure_cites(s)))
        return _fsr_scrub(s) if (is_fsr and s) else s

    vals = {
        "incident_in_brief":        val("incident_in_brief", "incident_in_brief"),
        "cause_of_loss":            val("cause_of_loss", "cause_of_loss"),
        "nature_extent_of_damage":  val("nature_extent_of_damage"),
        "observation_and_findings": val("observation_and_findings", "our_observations"),
    }
    # The loss narrative moved out of the Loss Details spec field continues here.
    oaf = vals["observation_and_findings"]
    narr = _strip_annexure_cites(_desc_narrative(raw, is_fsr))
    if narr:
        oaf = (oaf + "\n" + narr).strip() if oaf.strip() else narr
    # EAR commissioning validation stays the LAST point (the helper returns ""
    # for an ILA, so this is FSR-only).
    ear = _ear_claim_note(raw, report.get("report_type", ""), report.get("sub_type", ""))
    if ear:
        oaf = (oaf + "\n" + ear).strip() if oaf.strip() else ear
    vals["observation_and_findings"] = oaf

    if is_fsr:
        return [(lbl, vals[k]) for k, lbl in _OCC_LABELS if str(vals[k]).strip()]

    # ILA: ONE concise "Occurrence of Loss & Observation" list, written FOR the
    # ILA (repo_narrative._p_ila_occurrence) and never taken from an FSR.
    ila = val("ila_occurrence")
    if str(ila).strip():
        if raw.get(ILA_FINAL_MARK):
            # The FINAL asset. Composition already happened once, at report-data
            # assembly time, and what the Report Builder showed IS this text —
            # so the renderer prints it and changes nothing. Bullet glyphs and
            # line wrapping are the only differences a renderer may introduce.
            return [("", "\n".join(f"{BULLET} " + b
                                   for b in _as_bullets(ila)))]
        # A report saved before the asset was finalised (or assembled by a
        # caller that bypassed _generate_report_impl): compose here, once,
        # exactly as the finaliser would. Same function, so the two can never
        # drift apart.
        return [("", "\n".join(f"{BULLET} " + b for b in
                               _as_bullets(compose_ila_occurrence(
                                   dict(raw, ila_occurrence=ila)))))]

    # Fallback for reports generated before the ILA section existed: the four
    # stored fields merged, as they have always been rendered.
    merged = _merge_occurrence([vals[k] for k, _ in _OCC_LABELS])
    _delay = _intimation_delay_note(raw)
    if _delay:
        merged = (merged + chr(10) if merged else "") + chr(0x27a4) + " " + _delay
    return [("", merged)] if merged else []


def _build_features(report: dict) -> dict:
    """The printed report as {section: {"N.i Label": value}}."""
    raw = dict(report.get("raw_fields") or {})
    rt = (report.get("report_type", "ILA") or "ILA").upper()
    is_fsr = rt == "FSR"

    import copy
    _keep_token = _V2_KEEP_EMPTY.set(True)
    try:
        secs, tails = _v2_regroup(copy.deepcopy(report.get("sections") or {}),
                                  raw, rt)
    finally:
        _V2_KEEP_EMPTY.reset(_keep_token)

    ordered: List[Tuple[str, List[Tuple[str, str]]]] = []
    ordered.append((_V2_PREAMBLE,
                    [("Preamble", "\n\n".join(_compose_preamble_paras(raw, rt)))]))
    ordered.append((_V2_ABOUT, [("About the Insured",
                                 _vary_we(_about_scrub(_gc(raw.get("about_the_insured", "")))))]))
    for name in _V2_SECTION_ORDER:
        rows = secs.get(name) or []
        pairs = [(str(r.get("label", "")), str(r.get("value", "")))
                 for r in rows if r]
        if name.endswith("PROJECT DETAILS"):
            pairs.append(("Project Description",
                          _gc(raw.get("project_description", ""))))
        ordered.append((name, pairs))
    ordered.append((_V2_OBS, _obs_features(report, raw, is_fsr)))
    for tname, trows in tails or []:
        ordered.append((tname, [(str(r.get("label", "")), str(r.get("value", "")))
                                for r in trows if r]))
    if not is_fsr:
        ordered.append(("PHOTOGRAPHS",
                        [(f"Photograph {i}", os.path.basename(str(p)))
                         for i, p in enumerate(report.get("photo_paths") or [], 1)]))

    out: Dict[str, Any] = {}
    for sec_name, pairs in ordered:
        m = re.match(r"\s*(\d+)\.", sec_name)
        num = m.group(1) if m else ""
        body: Dict[str, str] = {}
        for i, (label, value) in enumerate(pairs, 1):
            label = _gl(label) or f"Field {i}"
            key = f"{num}.{i} {label}" if num else f"{i}. {label}"
            body[key] = str(value).strip() or _FEATURES_EMPTY
        if body:
            out[sec_name] = body
    return out


def _repo_doc_names(session_id: str) -> List[str]:
    """Uploaded document filenames for this case, from the doc repo.

    field_provenance often collapses to 'repo:multi', so it cannot name the
    files an annexure number refers to; the repo always can."""
    try:
        from backend.rag.ingestion import sanitize_id
        p = os.path.join(PROJECT_ROOT, "storage", "doc_repo",
                         f"{sanitize_id(session_id)}.json")
        with open(p, encoding="utf-8") as f:
            return list((json.load(f) or {}).get("documents") or {})
    except Exception:
        return []


def _write_features_json(report: dict, reports_dir: str,
                         session_id: str = "") -> str:
    """Write/merge <CASE>_Features.json next to the rendered report.

    Called from both renderers AFTER the page is built, so the annexure
    numbering recorded here is the numbering actually printed. A later FSR run
    merges into the same file instead of replacing it."""
    try:
        slug = _case_slug(report)
        path = os.path.join(reports_dir, f"{slug}_Features.json")
        payload: Dict[str, Any] = {}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    payload = json.load(f) or {}
            except Exception:
                payload = {}
        rt = (report.get("report_type", "ILA") or "ILA").upper()
        raw = report.get("raw_fields") or {}
        types = [t for t in (payload.get("report_types") or []) if t != rt]
        annex = {str(n): name for n, name in (_ANNEX_NB.get().register()
                                              if _ANNEX_NB.get() else [])}
        # names come back normalised (lowercase, no punctuation); pair them
        # with the real filenames wherever provenance still knows them
        known = {}
        for fn in list(_annex_known_files(report)) + _repo_doc_names(session_id):
            fn = _ANNEX_EXT_RE.sub("", str(fn)).strip()
            if not fn or fn.lower() == "multi":
                continue
            known.setdefault(_annex_key(fn), fn)
            # citations in stored fields have already been date-normalised
            # ("Adobe Scan 31 Jul 2026 _4_" -> "Adobe Scan 31-07-2026 4"), so
            # index the filename under that spelling as well
            known.setdefault(_annex_key(_norm_dates(fn)), fn)
        annex = {n: known.get(k, k) for n, k in annex.items()}

        sections = dict(payload.get("sections") or {})
        sections.update(_build_features(report))

        payload.update({
            "case": _case_ref(report, raw),
            "case_no": slug,
            "report_types": types + [rt],
            "latest_report_type": rt,
            "sub_type": report.get("sub_type", ""),
            "department": report.get("department", ""),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "annexures": annex or payload.get("annexures", {}),
            "sections": sections,
            # Kept even when the ILA does not print it — the FSR shows it.
            "hidden_fields": {
                "Affected Items Description":
                    _clean_desc_text(
                        _affected_items_split(raw)[0])
                    or _FEATURES_EMPTY,
            },
        })
        from backend.rag.atomic_state import write_json
        write_json(path, payload)
        log.info("Features JSON written: %s", path)
        return path
    except Exception as e:
        log.warning("Features JSON write failed: %s", e)
        return ""


def _annexure_src_line(rows, provenance):
    """Build the per-section source line, e.g.
    'Data as per (Annexure: Policy Copy; Intimation Mail)'.
    Sources come from field_provenance entries of the form 'repo:<filename>';
    manual/API/default sources are skipped. Returns '' when nothing to show."""
    docs = []
    for r in rows or []:
        k = (r or {}).get("key")
        if not k:
            continue
        srcv = str(((provenance or {}).get(k) or {}).get("source", ""))
        if not srcv.lower().startswith("repo:"):
            continue
        fn = srcv[5:].strip()
        if not fn or fn.startswith("default"):
            continue
        nm = re.sub(r"\.(pdf|docx?|xlsx?|jpe?g|png|txt)$", "", fn, flags=re.I).strip()
        if nm and nm not in docs:
            docs.append(nm)
    if not docs:
        return ""
    # Numbered here too — this line is drawn straight into the page and never
    # passes through _decorate/_write_rich, so it would otherwise keep filenames.
    return _annex_apply("Data as per (Annexure: " + "; ".join(docs[:6]) + ")")
def _strip_md(text):
    if not text: return ""
    text = re.sub(r"\*{1,3}(.*?)\*{1,3}",r"\1",text,flags=re.DOTALL)
    # report_text.MD_UNDERSCORE_RE: emphasis underscores sit outside a word.
    text = MD_UNDERSCORE_RE.sub(r"\1", text)
    text = re.sub(r"^\s*[-*#>]+\s*","",text,flags=re.MULTILINE)
    # Fix garbled rupee symbols
    text = text.replace("₹", "INR ").replace("■", "INR ")
    return _gc(text).strip()
def _fix_spacing(text):
    if not text: return ""
    text = space_number_units(text)
    for o,n in [("GROUNDMOUNTED","GROUND MOUNTED"),("SOLARPOWERPLANT","SOLAR POWER PLANT")]:
        text = text.replace(o,n)
    return text
def _fmt_inr(v):
    """Return amount as plain number — no currency symbol. Label in table already says Rs."""
    v = _gc(v)
    if not v: return v
    # Remove OCR garbage prefix (■ → I before digits)
    v = re.sub(r"^[■□▪▫●○◆◇I]+(?=\d)", "", v).strip()
    # Strip any existing currency prefix (₹, INR, Rs.)
    c = re.sub(r"^\s*(?:₹\s*|inr\.?\s*|rs\.?\s*)","",v,flags=re.I).strip()
    # Normalise trailing .00 → keep as-is (e.g. 11,11,00,00,000.00)
    return c if c else v
# "M/s." marks an ORGANISATION, so the test asks about legal/organisational
# FORM only. It used to ask about industry ("solar", "energy", "power") and
# even named insurers ("bajaj", "hdfc"), so a Burglary or Marine insured whose
# name carried no engineering vocabulary silently lost the prefix that the
# Engineering ones kept.
_ORG_FORM_RE = re.compile(
    r"\b(?:pvt|private|public|ltd|limited|llp|llc|inc|incorporated|corp|"
    r"corporation|co|company|firm|enterprises?|entp|industries|udyog|"
    r"traders?|trading|agencies|associates|brothers|bros|sons|"
    r"works|mills|factory|manufacturers?|exports?|imports?|"
    r"group|holdings|ventures|services|solutions|technologies|"
    r"international|overseas|and\s+co|&\s*co|&\s*sons)\b\.?", re.I)


def _fmt_name(v):
    v = _gc(v)
    if not v: return ""
    if re.match(r"^(?:m/s\.?|ms\.?|mr\.?|mrs\.?)\s",v,re.I): return v
    first = v.split("\n")[0]
    if _ORG_FORM_RE.search(first):
        return "M/s. "+v
    return v

# Every field whose value IS an amount. `fmt_money` leaves prose alone (it
# normalises the marked figures inside it instead), so a key that sometimes
# carries a formula ("5% of the claim amount subject to a minimum of 1,000")
# is safe to list here — which is why this set can cover the claim and
# assessment fields that previously printed a bare number.
_AMOUNT_KEYS = {"sum_insured_table","sum_insured_md_fire","sum_insured_md_mb",
                "sum_insured_bi_fire","sum_insured_bi_mb","md_intimated_loss",
                "preliminary_reserve","deductible_excess","erection_contract_value",
                "sum_insured_item","sum_insured_total","sum_insured_loi",
                "sum_insured_item_first_loss","provision_amount",
                # claim / assessment amounts. estimatedLoss and the claim bill
                # stay DIFFERENT fields — this only decides how each prints.
                "insured_claim","claim_bill_amount","estimated_loss",
                "md_estimated_loss","sum_insured","liability_under_policy",
                "fsr_uw_liability_amount","fsr_claim_salvage",
                "fsr_claim_depreciation"}

# Pure bare amount: digits/commas, optional decimals, optional "/-".
_PURE_AMT_RE = re.compile(r"^\d[\d,]*(?:\.\d+)?(?:\s*/-)?$")
def _rs(v):
    """Prefix "Rs. " when the value is a bare amount. Prose values (e.g.
    "5% of claim amount...") and non-numeric values left untouched."""
    v = (v or "").strip()
    return f"Rs. {v}" if _PURE_AMT_RE.match(v) else v
_NAME_KEYS = {"insured","insurer"}

# ─────────────────────────────────────────────────────────────────────────────
# Sum Insured — ONE normalizer, both renderers
#
# The SI table used to be built twice (once in the PDF path, once in the DOCX
# path) from three different shapes, which is why the two formats could drift
# apart. Everything now goes through _normalize_si_rows(), which accepts:
#
#   si_ai_rows v2  {sl_no, description, amount, level, section, value_kind}
#   si_ai_rows v1  {description, amount}            (no sl_no / level)
#   legacy keys    sum_insured_md_fire, ..., si_table_<custom>
#
# and returns canonical rows. A row with NO amount is kept, not dropped: the
# policy printed that line, so the report prints it too, with "Nil" against it.
# ─────────────────────────────────────────────────────────────────────────────
_SI_HEADER = ["Sl. No.", "Description", "Sum Insured / Limit of Indemnity"]
_SI_NIL = "Nil"

# Legacy per-key rows, in the order the report has always shown them.
_SI_LEGACY_KEYS = [
    ("Section I : Material Damage (Fire)", "sum_insured_md_fire"),
    ("Section I : Material Damage (Machinery Breakdown / Boiler Explosion / "
     "Electronic Equipment Insurance)", "sum_insured_md_mb"),
    ("Section II : Business Interruption (Fire – Loss of Profit)", "sum_insured_bi_fire"),
    ("Section II : Business Interruption (Machinery – Loss of Profit)", "sum_insured_bi_mb"),
    ("Item Sum Insured (First Loss)", "sum_insured_item_first_loss"),
    ("Item Sum Insured", "sum_insured_item"),
    ("Total Sum Insured", "sum_insured_total"),
    ("Sum Insured", "sum_insured_table"),
    ("Limit of Indemnity", "sum_insured_loi"),
]


def _si_label_override(raw_f, key, current):
    """Honour the report builder's rename (_label_<key>), stripping the
    "Sum Insured — " display prefix the editor adds."""
    o = str(raw_f.get(f"_label_{key}", "") or "").strip()
    if not o:
        return current
    low = o.lower()
    if low.startswith("sum insured —"):
        o = o.split("—", 1)[1].strip()
    elif low.startswith("sum insured -"):
        o = o.split("-", 1)[1].strip()
    return o or current


# Policy schedules carry their own outline numbering ("A.", "B. POLICY COVERAGE
# DETAILS", "1)", "2."). It is the SOURCE document's numbering, meaningless once
# the rows are re-ordered or filtered here, and it collides with our own Sl. No.
# column — so it is stripped and the heading printed in title case.
_SI_ENUM_RE = re.compile(r"^\s*(?:[A-Z]|[ivxIVX]{1,4}|\d{1,2})\s*[.)]\s+")


def _si_clean_desc(desc):
    """Strip the policy's own outline prefix; title-case a shouting heading."""
    d = _SI_ENUM_RE.sub("", str(desc or "")).strip()
    # ALL-CAPS headings ("POLICY COVERAGE DETAILS") read as shouting in the
    # table; mixed-case descriptions are left exactly as the policy wrote them.
    letters = [c for c in d if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        d = _smart_caps(d)
    return d


# ── Phase 15 — an ILA is a short interim document ────────────────────────────
# Target 5 pages. Priority, in this order: correct content, required content,
# compact layout, page count. So the levers are (1) a compact Sum Insured
# layout, (2) budgets on the two unbounded lists — the SI table and the policy
# name lists — where the overflow is COUNTED IN THE REPORT, never silently
# dropped. All of it is ILA-only; an FSR still prints everything.
ILA_PAGE_TARGET = 6
SI_FONT_PT = REPORT_FONT_PT   # 35.5: the SI table prints at the normal report
                              # size in BOTH renderers. A smaller type size is
                              # not a layout tool: a long table wraps and flows
                              # onto the next page instead.
# Phase 8: fields the surveyor fills in, shown as an explicit prompt rather than
# as "Awaited" (which reads like a fact the report is waiting on).
USER_FILL_PLACEHOLDER = "To be filled by user"

ILA_MAX_SI_ROWS = 14        # ~ one page of the compact table
ILA_MAX_LIST_ITEMS = 4
ILA_MAX_LIST_ITEM_CHARS = 80    # a name, not a recital of the clause wording
_POLICY_LIST_KEYS = ("policy_clauses", "policy_warranties", "policy_conditions",
                     "policy_exclusions", "policy_addon_covers")


# A heading carries no bullet; the values under it do (Policy Particulars
# formatting rule). Normalised at render so reports saved with the old shape
# ("➤ <b>Material Damage</b>" / "◦ 5% of claim amount ...") print correctly too.
_HEAD_BULLET_RE = re.compile(r"^\s*[•➤◦]\s*(<b>.*</b>)\s*$")
_CHILD_BULLET_RE = re.compile(r"^\s*[•➤]?\s*◦\s*")


def _policy_headings(v):
    out = []
    for ln in str(v or "").split("\n"):
        m = _HEAD_BULLET_RE.match(ln)
        if m:
            out.append(m.group(1))                  # bold heading, no bullet
        else:
            out.append(_CHILD_BULLET_RE.sub("➤ ", ln))   # its value is a bullet
    return "\n".join(out)


def _si_budget(rows, is_fsr):
    """Kept as a no-op pass-through: the Sum Insured table prints every row it
    is given. It used to cut the table at ILA_MAX_SI_ROWS and append
    "… and N further item(s)", which replaced real extracted values with a
    count. Content is now bounded by CLASSIFICATION (only genuine monetary sum
    insured rows qualify — repo_fill.is_si_amount) and by RELEVANCE, never by
    an arbitrary row cap."""
    return rows


def _list_budget(v, is_fsr):
    """Pass-through. The policy lists (clauses, warranties, conditions,
    exclusions, add-on covers) print in full: complete wording, no ellipsis, no
    "… and N more as per the policy schedule". What appears here is exactly
    what the report screen shows; the surveyor decides what belongs by
    selecting from the Policy Particulars dropdown, not the renderer."""
    return v


def _merge_si_selection(raw_rows, sel):
    """35.5 — put one Sum Insured dropdown candidate into the SI rows.

    The candidate normally IS one of the stored rows (the relevance pass simply
    did not tie it to this loss), so the merge marks that row relevant rather
    than adding a second copy. A candidate with no matching row — a "Nil" line
    the classifier kept out of the table — is inserted once, in the schedule's
    own position where its serial says it belongs. Previous selections are
    untouched: this only ever adds.
    """
    try:
        rows = json.loads(raw_rows) if isinstance(raw_rows, str) else list(raw_rows or [])
        if not isinstance(rows, list):
            return raw_rows
    except Exception:
        return raw_rows
    name = re.sub(r"\s+", " ", str(sel.get("name") or "")).strip().lower()
    amt = re.sub(r"[^\d]", "", str(sel.get("amount") or ""))
    if not name:
        return raw_rows
    for r in rows:
        if not isinstance(r, dict):
            continue
        if (re.sub(r"\s+", " ", str(r.get("description") or "")).strip().lower() == name
                and re.sub(r"[^\d]", "", str(r.get("amount") or "")) == amt):
            r["applies_to_loss"] = True     # already present — print it
            r["relevance"] = "selected by the surveyor"
            r["selected"] = True
            return json.dumps(rows, ensure_ascii=False)
    rows.append({
        "sl_no": str(sel.get("sl_no") or ""),
        "description": str(sel.get("name") or ""),
        "amount": str(sel.get("amount") or ""),
        "level": _si_level(sel),
        "section": str(sel.get("section") or ""),
        "value_kind": str(sel.get("value_kind") or "main_si"),
        "source_label": "",
        "source_file": str(sel.get("source_file") or ""),
        "applies_to_loss": True,
        "relevance": "selected by the surveyor",
        # 35.3(4): a genuine SI line the policy left at Nil prints as Nil once
        # the surveyor has explicitly asked for it.
        "selected": True,
    })
    return json.dumps(rows, ensure_ascii=False)


# ── Policy excess wording ───────────────────────────────────
# A policy schedule usually prints its excess row in capitals. That is the
# SOURCE's typography, not the report's: the report prints it in sentence case
# like every other value. Display normalisation only -- the condition itself
# (its percentage, its figure, its currency and its meaning) is untouched, and
# a value that is not shouting is left exactly as written.
_EXCESS_KEYS = {"policy_excess", "deductible_excess", "excess", "policy_deductible"}

# The row often repeats its own label ("EXCESS- 5% of ...") because the label
# column already says Excess. Only a leading label immediately followed by the
# value is dropped.
_EXCESS_LABEL_RE = re.compile(
    r"^\s*(?:policy\s+)?(?:excess|deductible)\s*(?:clause)?\s*[-:–—]\s*", re.I)

# Abbreviations the schedule writes in shorthand. Expanding them changes no
# figure and no meaning; it is the same normalisation as lowering the capitals.
_EXCESS_ABBR = ((re.compile(r"\bsub\.?\s+to\b", re.I), "subject to"),)

# Tokens that must keep the case they were written in: anything carrying a
# digit or a symbol, and acronyms/currency codes.
_EXCESS_KEEP_RE = re.compile(r"[\d%₹/]")
_EXCESS_ACRONYMS = {"INR", "AOA", "AOY", "MD", "BI", "FLOP", "MLOP",
                    "GST", "USD", "EUR", "AOG", "TSI", "LOI"}
# Written as ordinary words, not acronyms: capitalised, not shouted.
_EXCESS_TITLE = {"RS", "CR", "LAC", "LACS", "LAKH", "LAKHS", "NOS"}


def _excess_sentence_case(v: str) -> str:
    out = []
    for ln in str(v or "").split(chr(10)):
        body = ln
        lead = ""
        m = re.match(r"^\s*(?:[➤•◦*-]\s*)?", body)
        if m:
            lead, body = body[:m.end()], body[m.end():]
        tag = ""
        mt = re.match(r"^\s*(<b>.*?</b>)\s*$", body, re.S)
        if mt:                       # a bold heading row is a heading, not a value
            out.append(ln)
            continue
        letters = [c for c in body if c.isalpha()]
        if not letters or sum(c.isupper() for c in letters) / len(letters) < 0.7:
            out.append(ln)           # already mixed case: the source's wording wins
            continue
        body = _EXCESS_LABEL_RE.sub("", body)
        words = []
        for w in re.split(r"(\s+)", body):
            if not w.strip():
                words.append(w)
            elif w.strip(".,;:()").upper() in _EXCESS_TITLE:
                words.append(w.capitalize())
            elif _EXCESS_KEEP_RE.search(w) or w.strip(".,;:()").upper() in _EXCESS_ACRONYMS:
                words.append(w)
            else:
                words.append(w.lower())
        body = "".join(words)
        for rx, rep in _EXCESS_ABBR:
            body = rx.sub(rep, body)
        body = body.strip()
        if body and body[0].islower() and not _EXCESS_KEEP_RE.match(body[0]):
            body = body[0].upper() + body[1:]
        out.append(lead + tag + body)
    return chr(10).join(out)


# ── Security arrangement wording ─────────────────────────────────────────────
# Applied to the security fields only. Two things a scanned JIR does to this
# row: it writes counts as "2 no. of X" (a form the report should not print),
# and OCR turns a small set of security words into look-alikes. Both are
# corrections to the WORDING of an existing value — no count is created,
# changed or moved between fields here.
_SECURITY_KEYS = ("security_arrangement_name", "security_guards", "cctv_detail",
                  "security_arrangement")

# Generic OCR look-alikes seen on security rows. Whole words only, and only in
# these fields, so a genuine "clock" elsewhere in the report is untouched.
_SEC_OCR_FIX = {"clock": "lock", "clocks": "locks",
                "guerd": "guard", "guerds": "guards",
                "watchmen": "watchmen"}
_SEC_NO_OF_RE = re.compile(r"\b(\d+)\s*nos?\.?\s*of\s+([A-Za-z][A-Za-z-]*)",
                           re.I)


def _sec_wording(v: str) -> str:
    def _word(m):
        w = m.group(0)
        r = _SEC_OCR_FIX.get(w.lower())
        if not r:
            return w
        return r.upper() if w.isupper() else (r.capitalize() if w[:1].isupper() else r)

    s2 = re.sub(r"[A-Za-z]+", _word, str(v or ""))

    def _count(m):
        n, word = m.group(1), m.group(2)
        try:
            plural = int(n) != 1
        except Exception:
            plural = False
        # Only an ordinary lower-case noun is pluralised. "8 no. of CCTV
        # camera" must not become "8 CCTVs camera": the word after "of" is an
        # acronym qualifying the head noun, not the noun being counted.
        if (plural and word.islower() and word.isalpha()
                and not word.endswith("s")):
            word += "s"
        return f"{n} {word}"

    return _SEC_NO_OF_RE.sub(_count, s2)


# ── Relevant policy risk location ────────────────────────────────────────────
# A policy schedule routinely lists many insured locations. Extraction keeps
# every one of them (they are real policy data and stay in the field), but the
# report prints the risk location that the LOSS actually occurred at — printing
# ten addresses is not "Risk Location as per Policy", it is the schedule.
#
# Deterministic: the comparison is backend.rag.loc_match, the same PIN + token
# scorer that already decides "Is It Different Than Intended", so the two
# answers cannot disagree. No model call, nothing invented.
# address values: extraction artefacts ('-,', ',,') removed at render (clean_address)
_ADDRESS_KEYS = frozenset(("location_of_loss", "risk_location", "place_held_at", "place_held",
                           "windmill_location", "solar_risk_location", "solar_project_location",
                           "wtg_location", "wtg_project_location", "erection_project_location"))
_LOC_KEYS = ("solar_risk_location", "solar_project_location", "wtg_location",
             "wtg_project_location", "erection_project_location",
             "risk_location")

# "1) ...  2) ..." / "1. ... 2. ..." / "Location 3 : ..." — the shapes a policy
# schedule uses when it prints several locations inside one field.
_LOC_ITEM_RE = re.compile(
    r"(?:^|\s)(?=\d{1,2}\s*[).:]\s)",
    re.I)


def _loc_candidates(value: str) -> list:
    """Split a risk-location field into the separate locations it lists."""
    v = str(value or "").strip()
    if not v:
        return []
    parts = [p.strip(" ,;	") for p in v.split(chr(10))]
    parts = [p for p in parts if p]
    if len(parts) <= 1:
        parts = [p.strip(" ,;	") for p in _LOC_ITEM_RE.split(v)]
        parts = [p for p in parts if p]
    # A line that is only a serial/label is a fragment of the next one, not a
    # location of its own.
    out = []
    for p in parts:
        if len(re.sub(r"[^A-Za-z]", "", p)) < 4 and out:
            out[-1] = (out[-1] + " " + p).strip()
        else:
            out.append(p)
    return out


def _relevant_risk_locations(value: str, loss_location: str) -> str:
    """Keep only the policy location(s) supported by the authoritative Location
    of Loss. Every extracted location stays in the underlying field; this is a
    presentation-layer selection.

    - one candidate, or no Location of Loss to judge against -> unchanged
      (nothing to choose between, and a filter with no evidence would be a
      guess);
    - one or more candidates match -> those, in the schedule's own order;
    - several candidates and none is supported -> "" so the field falls to the
      existing not-available handling rather than asserting all of them.
    """
    cands = _loc_candidates(value)
    if len(cands) <= 1 or not str(loss_location or "").strip():
        return value
    try:
        from backend.rag.loc_match import location_match
    except Exception:
        return value
    keep = [c for c in cands if location_match(loss_location, c)[0]]
    if not keep:
        return ""
    if len(keep) == len(cands):
        return value          # every location matches — nothing was filtered
    return chr(10).join(keep)


def _selection_key(name, amount="") -> tuple:
    """Identity of a Report Builder item, independent of case, document and
    section. Two rows are the same item when their names normalise equal and,
    for a valued row, their digits match."""
    return (" ".join(str(name or "").split()).strip().lower(),
            re.sub(r"[^\d]", "", str(amount or "")))


def _apply_report_selections(session_id, fields, prov):
    """Explicit Report Builder selections become part of the report data.

    ONE generic mechanism for every selectable policy-item list — clauses,
    warranties, conditions, exclusions, covers/add-ons, excess and Sum Insured.
    It runs AFTER manual_fields and after the stored field_overrides, because
    the editor posts the WHOLE field set on every download: a merge performed
    before that point is silently overwritten by the editor's own (pre-
    selection) copy of `si_ai_rows` and `policy_*`, which is why an explicitly
    selected item never reached the PDF.

    Authoritative in both directions:
      - a selected item is added if extraction did not already list it;
      - a Sum Insured row that is no longer selected loses the `selected` mark,
        so an unselected row cannot survive in a stale copy of the rows.
    Nothing extracted is destroyed: `si_ai_rows` keeps every row, and a policy
    list only ever gains a line.

    Returns the set of field keys it touched.
    """
    touched = set()
    try:
        from backend.db.user_overrides_db import get_overrides as _get_ov
        sels = list((_get_ov(session_id) or {}).get("clause_selections") or [])
    except Exception as _e:
        log.debug("Clause selections unavailable: %s", _e)
        return touched

    si_sels = [x for x in sels
               if str(x.get("list") or "").strip().lower() == "sum_insured"]
    # Removal semantics: any `selected` mark left on a row the surveyor is no
    # longer selecting is stale state and is cleared before the current picks
    # are applied.
    raw_si = fields.get("si_ai_rows", "")
    if raw_si:
        try:
            _rows = json.loads(raw_si) if isinstance(raw_si, str) else list(raw_si or [])
        except Exception:
            _rows = None
        if isinstance(_rows, list):
            keep = {_selection_key(x.get("name"), x.get("amount")) for x in si_sels}
            changed = False
            for _r in _rows:
                if not isinstance(_r, dict) or not _r.get("selected"):
                    continue
                if _selection_key(_r.get("description"), _r.get("amount")) not in keep:
                    _r.pop("selected", None)
                    if str(_r.get("relevance") or "").lower() == "selected by the surveyor":
                        _r["applies_to_loss"] = False
                        _r["relevance"] = ""
                    changed = True
            if changed:
                fields["si_ai_rows"] = json.dumps(_rows, ensure_ascii=False)
                touched.add("si_ai_rows")

    for _sel in sels:
        _name = str(_sel.get("name") or "").strip()
        if not _name:
            continue
        _lst = str(_sel.get("list") or "clauses").strip().lower()
        if _lst == "sum_insured":
            fields["si_ai_rows"] = _merge_si_selection(
                fields.get("si_ai_rows", ""), _sel)
            prov["si_ai_rows"] = {"source": "manual"}
            touched.add("si_ai_rows")
            continue
        _key = "policy_" + _lst
        _cur = str(fields.get(_key, "") or "")
        _norm = _selection_key(_name)[0]
        if any(_selection_key(re.sub(r"^\s*[➤•◦*-]\s*", "", _ln))[0] == _norm
               or _norm in _selection_key(_ln)[0]
               for _ln in _cur.split(chr(10)) if _ln.strip()):
            continue                          # already listed by extraction
        fields[_key] = (_cur.rstrip() + chr(10) if _cur.strip() else "") + "➤ " + _name
        prov[_key] = {"source": "manual"}
        touched.add(_key)
    return touched


_SI_OVERFLOW_RE = re.compile(
    r"(?:and\s+\d+\s+(?:further|more)\b|further\s+item\(s\)|"
    r"as\s+scheduled\s+in\s+the\s+policy|as\s+per\s+the\s+policy\s+schedule)",
    re.I)


def _si_level(r) -> int:
    """A Sum Insured row's nesting depth. 0 = SECTION HEADING.

    Written once because `int(r.get("level", 1) or 1)` is wrong: level 0 is
    falsy, so every heading was silently read as a level-1 item and the
    schedule's top level disappeared from the hierarchy.
    """
    v = r.get("level") if hasattr(r, "get") else None
    if v is None or str(v).strip() == "":
        return 1
    try:
        return int(v)
    except (TypeError, ValueError):
        return 1


_SI_BLANK_RE = re.compile(r"^\s*(?:nil|none|n\.?\s*/?\s*a\.?|not\s+covered|0|-|\u2014)\s*$",
                         re.I)


def _si_blank_amount(v) -> bool:
    """The schedule printed the row but no figure against it (blank, Nil, N/A,
    Not Covered, 0). Distinct from a value that is simply not a sum insured."""
    a = str(v or "").strip()
    return (not a) or bool(_SI_BLANK_RE.match(a))


def _si_row_relevant(r) -> bool:
    """EXPLICITLY judged relevant to this loss.

    Deliberately strict, and only used to decide whether a row the policy
    printed with NO figure earns a place in the table. A missing flag is absent
    information, not a judgement: treating it as relevant would print every
    figure-less caption an older repo carries. The opposite, fail-open rule
    ("no flag = keep") governs rows that DO carry a value — see
    _si_keep_relevant.
    """
    return r.get("applies_to_loss") is True


def _si_monetary_only(rows):
    """A Sum Insured row is a MONETARY DECLARED VALUE — never a clause, a
    warranty, a condition, an exclusion, an excess/deductible, a cover caption,
    a percentage, a "COVERED UPTO ..." marker or a claim-amount formula. Those
    belong to their own Policy Particulars categories and each still prints
    there with its full text; letting them into this table is what filled it
    with non-values and pushed the real figures off the page.

    Applied here (and not only where the rows are built) so re-rendering an
    already-saved report is filtered too.
    """
    from backend.rag.repo_fill import is_si_amount
    # 35.1/35.3: a row that is itself an overflow marker ("... and 71 further
    # item(s) as scheduled in the policy") is a count, not a value. The writer
    # is gone, but a report saved by an older build still carries the row in
    # its sections, so it is dropped here — at the one place every renderer and
    # every re-render passes through.
    rows = [r for r in rows
            if not _SI_OVERFLOW_RE.search(str(r.get("description", "")))]
    def _head(r):
        return (_si_level(r) <= 0
                or str(r.get("value_kind", "")) == "section")

    kept = [r for r in rows
            if _head(r)
            or r.get("selected")
            or is_si_amount(r.get("amount"))
            # P0-C: a row the schedule prints under Sum Insured with NO figure
            # (blank / "Nil" / "N/A") and that the relevance pass tied to THIS
            # loss stays in the table and prints as Nil. "This cover responds
            # and carries no declared value" is a finding the report must
            # state; only an IRRELEVANT figure-less row is held back.
            or (_si_blank_amount(r.get("amount")) and _si_row_relevant(r))]
    out = []
    for i, r in enumerate(kept):
        # A heading survives when a real row still belongs under it ANYWHERE
        # below — testing only the next row dropped a Section whose next line
        # was a subsection heading, flattening the schedule's hierarchy.
        if _head(r) and not any(not _head(n) for n in kept[i + 1:]):
            continue              # heading whose rows all failed to qualify
        out.append(r)
    return out


def _si_keep_relevant(rows):
    """Phase 13: print the Sum Insured rows that govern THIS loss.

    `applies_to_loss` is set by the policy-extraction prompt (doc_repo rule 13)
    from the reported cause and the affected property. AUTOMATIC INCLUSION
    FAILS CLOSED: only an explicit true verdict prints. A row with no verdict
    is absent information, not a judgement that it applies — it stays in
    si_ai_rows with its flag, is offered in the Sum Insured dropdown, and
    prints the moment the surveyor selects it (`selected`). A section heading
    left with no children is dropped with them.

    There is deliberately no "if the filter empties the table, abandon it"
    fallback: that is fail-open auto-inclusion, and an empty table with every
    row one click away is a visible state, while a table of unjudged rows is a
    silent claim that they all govern this loss.
    """
    def keep(r):
        if r.get("selected"):
            return True                   # the surveyor put it back
        if r.get("_prerelevance"):
            # v1 / legacy flat data from before the relevance pass existed. Not
            # the pass's silence — the pass never saw it, and there is no
            # candidate list to restore it from, so it is not withheld. Set in
            # exactly one place, _normalize_si_rows.
            return True
        v = r.get("applies_to_loss")
        if isinstance(v, str):
            return v.strip().lower() in ("true", "yes", "1")
        return v is True

    kept = [r for r in rows if keep(r) or _si_level(r) <= 0
            or str(r.get("value_kind", "")) == "section"]
    def _head(r):
        return _si_level(r) <= 0 or str(r.get("value_kind", "")) == "section"

    from backend.rag.repo_fill import (si_heading_has_children as _RF_si_heading_has_children,
                                       si_section_value as _RF_si_section_value)
    out = []
    for i, r in enumerate(kept):
        # A heading goes only when NOTHING is left under it. Looking at the
        # next row alone dropped a Section whose next line was a subsection
        # heading, flattening Section -> subsection -> item. A section line
        # that carries its own applicable figure IS a Sum Insured row.
        if (_head(r) and not _RF_si_heading_has_children(kept, i, _head)
                and not _RF_si_section_value(r)):
            continue                      # heading whose children all went
        out.append(r)
    # Nothing is lost: a filtered row is still stored in si_ai_rows with its
    # flag and its `relevance` reason, still editable in the report builder,
    # and still counted by the validators. Only the printed table is narrowed.
    return out


def _si_number_rows(rows):
    """Sl. No. generated here, never taken from the AI (Phase 12).

    Numbered 1..N over the rows ACTUALLY printed, after deletions and filtering.
    Section headings and rows with no figure of their own are left unnumbered —
    they are captions, not entries.
    """
    n = 0
    for r in rows:
        is_heading = (_si_level(r) <= 0
                      or str(r.get("value_kind", "")) == "section")
        if is_heading or not str(r.get("amount", "") or "").strip():
            r["sl_no"] = ""
            continue
        n += 1
        r["sl_no"] = str(n)
    return rows


def _normalize_si_rows(raw_f):
    """Canonical SI rows for both renderers.
    Returns [{sl_no, description, amount, level, value_kind, key}]."""
    import json as _json
    rows = []
    # Rows the user deleted in the report builder (keys si_ai_row_N).
    dropped = set()
    try:
        _d = raw_f.get("_si_deleted_keys")
        if _d:
            dropped = {str(x) for x in _json.loads(_d)}
    except Exception:
        dropped = set()
    ai_raw = _gc(raw_f.get("si_ai_rows", ""))
    if ai_raw:
        try:
            parsed = _json.loads(ai_raw)
        except Exception:
            parsed = None
        if isinstance(parsed, list):
            for i, item in enumerate(parsed):
                if not isinstance(item, dict):
                    continue
                desc = str(item.get("description", "") or "").strip()
                if not desc:
                    continue
                key = f"si_ai_row_{i}"
                if key in dropped:
                    continue
                try:
                    level = int(item.get("level", 1) or 0)
                except Exception:
                    level = 1
                rows.append({
                    "sl_no": "",          # generated below, never from the AI
                    # one logical phrase (source wraps / tabs / glued commas
                    # gone), Smart Title Case per item when the source shouts
                    "description": smart_title(collapse_source_soft_wraps(_si_clean_desc(
                        _si_label_override(raw_f, key, desc)), phrase=True), segments=True),
                    "amount": str(item.get("amount", "") or "").strip(),
                    "level": max(0, min(level, 4)),
                    "value_kind": str(item.get("value_kind", "") or "main_si"),
                    # A heading's scope (si_heading_has_children) is bounded by
                    # the next heading of a DIFFERENT section.
                    "section": str(item.get("section", "") or ""),
                    "key": key,
                    # Step 13: the relevance verdict must survive into the row
                    # the renderer sees. Without these two the filter below
                    # saw no flag on ANY row and kept the whole schedule.
                    #
                    # ONE distinction, made here and nowhere else: a row that
                    # carries the KEY was produced by the relevance pipeline
                    # (repo_fill._si_row always writes a real boolean), so its
                    # verdict — true, false or null — decides, and a null is a
                    # row nothing judged, which does not auto-print. A row with
                    # NO key at all is v1/legacy data from before the pass
                    # existed: withholding it would empty the Sum Insured table
                    # of every older case with no candidate list to restore it
                    # from, so it is treated as included and says why.
                    "applies_to_loss": item.get("applies_to_loss"),
                    "relevance": str(item.get("relevance", "") or ""),
                    "_prerelevance": "applies_to_loss" not in item,
                    # 35.5: a row the surveyor picked from the Sum Insured
                    # dropdown prints unconditionally — Nil value included.
                    "selected": bool(item.get("selected")),
                })
    if rows:
        return _si_number_rows(_si_monetary_only(_si_keep_relevant(rows)))

    # ── Legacy flat keys (v1 data, or a case that never ran the repo) ───────
    candidates = list(_SI_LEGACY_KEYS)
    for rk, rv in raw_f.items():
        if rk.startswith("si_table_") and rv:
            candidates.append((raw_f.get(f"_label_{rk}",
                               rk.replace("si_table_", "").replace("_", " ").title()), rk))
    for label, key in candidates:
        val = _gc(raw_f.get(key, "")).strip()
        if not val:
            continue
        rows.append({
            "sl_no": "",
            "description": _si_clean_desc(_si_label_override(raw_f, key, label)),
            "amount": val,
            "level": 1,
            "value_kind": "main_si",
            "key": key,
            # A flat sum_insured_* field is the policy's own headline Sum
            # Insured as the pipeline extracted it; no relevance pass ever ran
            # over it, so "unjudged" here does not mean "held back".
            "_prerelevance": True,
        })
    return _si_number_rows(_si_monetary_only(_si_keep_relevant(rows)))


def _si_amount_text(amount):
    """Render an SI amount cell. Empty means the policy printed the row but no
    figure -> "Nil". An explicit "N/A" / "Not Covered" / "0" is the policy's own
    wording and is preserved verbatim (they do not mean the same thing)."""
    a = str(amount or "").strip()
    if not a:
        return _SI_NIL
    # Every rendered monetary value carries "Rs." — the column heading is
    # "Sum Insured / Limit of Indemnity" and names no currency, so the figure
    # has to. A policy's own non-monetary wording ("N/A", "Not Covered", a
    # percentage, a time limit) is not an amount and fmt_money returns it
    # unchanged.
    return fmt_money(a) or a


def _applicable_limits_text(raw_val):
    """policy_applicable_limits JSON (POLICY_ENGINE=v2 only) -> the text of the
    'Applicable Limits / Sub-limits' row (plan 17 Q4): each triggered limit the
    derivation resolved, as printed, one bullet each. A limit is NEVER a Sum
    Insured row. '' when the field is absent or unusable (v1 never writes it)."""
    import json as _json
    try:
        parsed = _json.loads(str(raw_val or "").strip() or "[]")
    except Exception:
        return ""
    lines = []
    for r in parsed if isinstance(parsed, list) else []:
        if not isinstance(r, dict):
            continue
        desc = re.sub(r"\s+", " ", str(r.get("description") or "")).strip()
        lim = re.sub(r"\s+", " ", str(r.get("limit") or "")).strip()
        if desc and lim:
            lines.append(f"• {desc}: {fmt_money(lim) or lim}")
    return "\n".join(lines)


def _coi_table_from_field(raw_val):
    """co_insurance_rows JSON -> the 3-column nested table both renderers draw.
    Returns [] when the field is absent or unusable."""
    import json as _json
    s = str(raw_val or "").strip()
    if not s:
        return []
    try:
        parsed = _json.loads(s)
    except Exception:
        return []
    if not isinstance(parsed, list) or not parsed:
        return []
    out = [["S. No.", "Insurers", "%"]]
    for i, r in enumerate(parsed, 1):
        if not isinstance(r, dict):
            continue
        insurer = str(r.get("insurer", "") or "").strip()
        if not insurer:
            continue
        out.append([str(r.get("sno", "") or i).strip() or str(i), insurer,
                    str(r.get("percent", "") or "").strip()])
    return out if len(out) > 1 else []


def _si_esc(s):
    """Policy row labels are verbatim text ("Plant & Equipments to be Erected"),
    and reportlab parses Paragraph content as markup — a bare & or < raises.
    Escape them; these cells carry no intentional markup."""
    return (str(s or "").replace("&", "&amp;")
                        .replace("<", "&lt;").replace(">", "&gt;"))

# "Loss Items Specifications:" restructure — parent bold bullet + one "◦"
# child bullet per ';'-separated spec (instead of one long semicolon paragraph).
_LOSS_SPEC_HDR_RE = re.compile(
    r"^\s*[•➤\-\*]?\s*loss\s+items?\s+specifications?\s*:?\s*", re.I)

def _split_loss_spec(v):
    """In affected-items text: the 'Loss Items Specifications:' bullet becomes
    a bold parent bullet, and every following bullet line is split at ';' into
    '◦ ' child lines (renderers draw them as deeper-indented dot points)."""
    if not v or not re.search(r"loss\s+items?\s+specifications?", str(v), re.I):
        return v
    out, in_spec = [], False
    for ln in str(v).split("\n"):
        m = _LOSS_SPEC_HDR_RE.match(ln)
        if m and not in_spec:
            # The "Loss Items Specifications:" label is scaffolding, not
            # content — the section itself already says what it is. Drop the
            # heading and keep what follows as the loss description.
            in_spec = True
            rest = ln[m.end():].strip()
            if rest:
                out.append("➤ " + rest)
        elif in_spec and _is_marker_line(ln.strip()):
            # One consolidated point per damaged material — the semicolons
            # inside it are part of that description, not a reason to split it
            # into a dozen fragments.
            out.append("➤ " + re.sub(r"^\s*[•➤◦]\s*", "", ln).strip())
        else:
            out.append(ln)
    return "\n".join(l for l in out if l.strip())


# -- Affected Items: narrative vs specification ---------------------------
# "Affected Items Name and Specification" (Loss Details) must carry ONLY the
# item names + their specs. The loss narrative ("During the course of our
# survey we observed ...") belongs in Section 8 (Occurrence of Loss and
# Observations), so it is split out here and appended to Observation and
# Findings by both renderers.
_SPEC_HDR_LINE_RE = re.compile(r"^\s*[\u2022\u27a4\u25e6\-\*]?\s*(?:<b>)?\s*loss\s+items?\s+specifications?", re.I)
_DESC_LBL_RE = re.compile(r"^\s*[\u2022\u27a4\u25e6]?\s*description\s*:?\s*$", re.I)
_NARR_BULLET_LEN = 180   # ponytail: spec lines are short, narrative bullets run long
_SPEC_KEY_RE = re.compile(
    r"\b(?:quantity|qty|rate|amount|make\s*/\s*model|model|serial|size|"
    r"capacity|rating|length)\s*:", re.I)


def _split_desc_narrative(v):
    """Split affected-items text into (narrative, specification).

    Anything after a bare "Description:" label, and any over-long bullet before
    the "Loss Items Specifications:" heading, is narrative. Everything else
    (item names, the spec block) stays in Loss Details."""
    if not v:
        return "", ""
    narr, spec, mode, seen_hdr = [], [], "spec", False
    for ln in str(v).split("\n"):
        if _DESC_LBL_RE.match(ln):
            mode = "narr"
            continue
        if _SPEC_HDR_LINE_RE.match(ln):
            mode, seen_hdr = "spec", True
        elif seen_hdr:
            mode = "spec"          # everything under the heading is specification
        elif (mode == "spec" and ln.strip().startswith(("\u2022", "\u27a4", "\u25e6"))
              and len(ln.strip()) > _NARR_BULLET_LEN
              and not _SPEC_KEY_RE.search(ln)):
            mode = "narr"
        (narr if mode == "narr" else spec).append(ln)
    return "\n".join(narr).strip(), "\n".join(spec).strip()


def _affected_items_raw(raw):
    """Source text for the affected-items field, same precedence the Loss
    Details builder uses."""
    v = _gc(raw.get("affected_items_specification", ""))
    if v:
        return v
    return _gc(raw.get("item_description", "") or raw.get("affected_item_spec", ""))


def _affected_items_split(raw):
    """(narrative, specification) of the affected-items text.

    A value the canonical structured builder wrote (repo_fill marks it with
    AFFECTED_ITEMS_STRUCTURED_KEY) IS a specification, whatever its length:
    one item per line, and its context -- a cheque number, a serial, a model,
    a location, an amount -- belongs to the item. The long-bullet heuristic of
    _split_desc_narrative is for model-written prose only; applied to a long
    structured line it demoted the item to narrative, the ILA composer
    discarded it, and the cell printed "To Be Filled By User"."""
    from backend.rag.repo_fill import AFFECTED_ITEMS_STRUCTURED_KEY
    v = _affected_items_raw(raw)
    if (str(raw.get(AFFECTED_ITEMS_STRUCTURED_KEY) or "").strip()
            and _gc(raw.get("affected_items_specification", ""))):
        return "", v
    return _split_desc_narrative(v)


def _desc_narrative(raw, is_fsr=False):
    """The loss-narrative half of the affected-items text.

    ILA prints it inside Observation and Findings (Loss Details shows name +
    spec only). An FSR prints it as the 'Description:' block of the Loss
    Details cell instead, so it must NOT be repeated in Section 8."""
    if is_fsr:
        return ""
    return _clean_desc_text(_affected_items_split(raw)[0])


def _desc_narrative_fsr(raw) -> str:
    """An FSR's description of the loss (the narrative half of the affected-items
    text), printed as its own row above the affected-items table."""
    return _clean_desc_text(_affected_items_split(raw)[0])


def _norm_item_text(s) -> str:
    """Lower-case, markup-free, punctuation-free form for a containment test."""
    return re.sub(r"[^a-z0-9]+", " ",
                  re.sub(r"</?b>", "", str(s or "")).lower()).strip()


def _name_in_spec(name: str, spec: str) -> bool:
    """Is the affected-item NAME already stated inside the specification block?

    Compared on normalised text, and per LINE: "DC Cable" appearing inside a
    longer specification line is not the same statement as the claim-level
    name line, but a line that already IS the name must not be repeated.
    """
    n = _norm_item_text(name)
    if not n:
        return True
    if any(_norm_item_text(ln) == n for ln in str(spec or "").split("\n")):
        return True
    # The name IS one line's item, up to an OCR spelling variant (one letter
    # misread): every word of the name is in the line and every word of the
    # line's ITEM part (before its bracketed / dashed specification) is in the
    # name. 'Theft/DC cable got Theft' over 'DC Cable 4 sq mm' is still two facts.
    from difflib import SequenceMatcher
    words = lambda s: [w for w in re.findall(r"[a-z0-9]+", _norm_item_text(s)) if len(w) > 2]
    has = lambda ws, pool: all(any(w == x or (min(len(w), len(x)) >= 5 and
                                              SequenceMatcher(None, w, x).ratio() >= 0.84)
                                   for x in pool) for w in ws)
    nw = words(name)
    for ln in str(spec or "").split("\n"):
        item = re.split(r"\(|\s[-–—]\s", re.sub(r"^\s*[•◦➤*\-]\s*", "", ln), 1)[0]
        if nw and has(nw, words(ln)) and has(words(item), nw):
            return True
    return False


def _compose_affected_items(raw, is_fsr=False):
    """Value for 'Affected Items Name and Specification'.

    ILA: <name lines> + <Loss Items Specifications block>
    FSR: <name lines> + 'Description:' + <narrative> + <specification block>
    Both are cleaned of document attribution and 'not stated' filler."""
    narr, spec = _affected_items_split(raw)
    # The claim-level AFFECTED ITEM NAME and the per-item SPECIFICATION list are
    # two different facts, and the template's cell is "Affected Items Name and
    # Specification" — it carries both. The name used to be prepended ONLY when
    # the specification had come from item_description, so on every case whose
    # documents carried a real item list (`affected_items_specification`) the
    # name — "Theft/DC cable got Theft" — was silently dropped from the report
    # while still showing in the Report Builder. The name leads, the itemised
    # specification follows, and neither is printed twice.
    nm = _gc(raw.get("affected_item_name", ""))
    if is_cause_phrase(nm, _gc(raw.get("cause_of_loss_short", ""))):
        nm = ""                     # a cause ("Due to flood.") is never the item
    if not spec:
        spec = nm
    elif nm and not _name_in_spec(nm, spec):
        spec = nm + "\n" + spec
    spec = _clean_spec_text(_split_loss_spec(spec))
    if not (is_fsr and narr):
        return spec
    # split the cleaned spec into the name part and the specification block so
    # the Description can sit between them
    lines = spec.split("\n")
    cut = len(lines)
    for i, ln in enumerate(lines):
        if _SPEC_HDR_LINE_RE.match(re.sub(r"</?b>", "", ln)):
            cut = i
            break
    head, tail = lines[:cut], lines[cut:]
    parts = [p for p in ("\n".join(head).strip(),
                         "Description:\n" + _clean_desc_text(narr),
                         "\n".join(tail).strip()) if p.strip()]
    return "\n".join(parts).strip()


# Spec lines must be clean: no document attribution, no "not stated" filler,
# no pending-action sentences. Applied to the specification half only.
_SPEC_PAREN_RE = re.compile(
    r"\s*\([^()]*\b(?:as\s+per|annexure|jir|fir|not\s+stated|not\s+available|"
    r"not\s+mentioned|not\s+provided|not\s+specified|documents?|invoices?|"
    r"statement|report)\b[^()]*\)", re.I)
# "as per the invoice" is document attribution and goes; "as per IS 1554/7098"
# is part of the specification and stays.
_SPEC_ASPER_RE = re.compile(
    r"\s*,?\s*\bas\s+per\s+(?:the\s+)?[^,;.\n]{0,40}?"
    r"\b(?:jir|fir|mom|invoice|bill|purchase\s+order|\bpo\b|policy|"
    r"intimation|statement|document|record|report|annexure|estimate)s?\b"
    r"[^,;.\n]*", re.I)
_SPEC_DROP_RE = re.compile(
    r"\bnot\s+(?:stated|available|mentioned|provided|specified|known)\b"
    r"|\bsubject\s+to\b|\bmegger\b|\bquantification\b"
    r"|\breferred\s+(?:to\s+)?in\s+(?:the\s+)?(?:jir|fir)\b"
    r"|\bto\s+be\s+(?:reconciled|ascertained|confirmed|verified)\b", re.I)


# Absence filler the model still emits inside a spec value ("make: not stated
# in documents", "dimensions: not stated") even when the prompt forbids it. In
# prose the whole clause is dropped; in a spec line the label goes with it.
_ABSENCE_CLAUSE_RE = re.compile(
    r"\s*[;,]?\s*[^;,()\n]{0,40}?\bnot\s+"
    r"(?:stated|available|mentioned|provided|specified|known)\b"
    r"(?:\s+in\s+(?:the\s+)?documents?)?", re.I)
# parentheticals that only say a value is missing — dropped from prose too
_ABSENCE_PAREN_RE = re.compile(
    r"\s*\([^()]*\bnot\s+(?:stated|available|mentioned|provided|specified|"
    r"known)\b[^()]*\)", re.I)
# "as per the JIR", "as recorded in the joint inspection record", "as per the
# invoice" — the report must not name where a value came from.
_DOC_ATTR_RE = re.compile(
    r"\s*,?\s*\b(?:as\s+(?:per|recorded\s+in|stated\s+in|noted\s+in|"
    r"mentioned\s+in|reported\s+in|submitted\s+(?:vide|in))|vide)\s+"
    r"(?:the\s+)?[^,;.()\n]{0,60}?"
    r"(?:jir|fir|joint\s+inspection[^,;.()\n]*|mom|minutes[^,;.()\n]*|"
    r"invoice[s]?|bill[s]?|purchase\s+order|po|policy|intimation|"
    r"statement[s]?|document[s]?|record[s]?|report)\b", re.I)


def _clean_desc_text(v):
    """Prose cleaner for the affected-items Description / narrative half:
    strips document attribution and 'not stated in documents' filler, keeping
    the sentence intact. (The spec half uses the stricter _clean_spec_text.)"""
    if not v:
        return v
    out = []
    for ln in str(v).split("\n"):
        # NOTE: prose keeps its "(Annexure: N)" citations — that is the
        # report's own referencing convention. Only absence parentheticals go.
        ln = _ABSENCE_PAREN_RE.sub("", ln)
        ln = _DOC_ATTR_RE.sub("", ln)
        ln = _ABSENCE_CLAUSE_RE.sub("", ln)
        ln = re.sub(r"\s+([.,;])", r"\1", ln)
        ln = re.sub(r"\s{2,}", " ", ln).rstrip(" ;,")
        if _spec_line_empty(ln):
            continue
        if not ln.rstrip().endswith((".", ":", "!", "?")) and len(ln) > 40:
            ln = ln.rstrip() + "."
        out.append(ln)
    return "\n".join(out).strip()


def _spec_line_empty(ln):
    t = re.sub(r"^[\s\u2022\u27a4\u25e6\-\*]+", "", ln).strip()
    if not t:
        return True
    # a label whose value was stripped away ("make/model:")
    return t.endswith(":") and "<b>" not in t


def _clean_spec_text(v):
    """Strip document references and 'not stated' filler from the affected-items
    specification. Name + spec only."""
    if not v:
        return v
    out = []
    for ln in str(v).split("\n"):
        if _SPEC_DROP_RE.search(ln) and "<b>" not in ln:
            # strip the absence clause and its label first — a spec line often
            # carries several ';'-joined facts and only one of them is filler
            ln2 = _ABSENCE_CLAUSE_RE.sub("", _SPEC_PAREN_RE.sub("", ln))
            if _SPEC_DROP_RE.search(ln2):
                continue            # whole line is filler
            ln = ln2
        ln = _SPEC_PAREN_RE.sub("", ln)
        ln = _DOC_ATTR_RE.sub("", ln)
        ln = _SPEC_ASPER_RE.sub("", ln)
        ln = re.sub(r"\s{2,}", " ", ln).rstrip(" ;,\u2014-")
        if _spec_line_empty(ln):
            continue
        out.append(ln)
    # a spec heading with every child removed is noise
    while out and _SPEC_HDR_LINE_RE.match(re.sub(r"</?b>", "", out[-1])):
        out.pop()
    return "\n".join(out).strip()


# ── FSR wording rules (spec: Guidelines for Report) ──────────────────────────
# Rule 1: an FSR must never contain ILA/LOR wording — the FSR is issued after
# all documents are received, so "Interim Loss Advice" and "Letter of
# Requirements" references are impossible. Applied at RENDER time so cached
# ILA-generated narratives are also cleaned when re-used for an FSR.
def _fsr_scrub(v):
    if not v:
        return v
    s = str(v)
    s = re.sub(r"(?:Interim|Immediate)\s+Loss\s+Advice(\s+Report)?"
               r"(\s*\(\s*ILA\s*\))?", "Final Survey Report", s, flags=re.I)
    s = re.sub(r"\bILA\b", "Final Survey Report", s)
    # drop whole sentences that reference the Letter of Requirements / LOR
    s = re.sub(r"[^.!?\n•➤◦]*\b(?:Letter\s+of\s+Requirements?|LOR)\b[^.!?\n]*[.!?]?\s*",
               "", s, flags=re.I)
    s = re.sub(r"^[•➤◦]\s*$", "", s, flags=re.M)  # emptied bullets
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# "About the Insured" is about the INSURED — plant capacities and unit lists
# ("400 TPD solvent extraction plant", "15 MW co-generation plant") belong to
# Project Details. The prompts forbid it; this drops it from narratives written
# before that rule, at render time, so re-renders are clean too.
_PROJECT_SENT_RE = re.compile(
    r"\b\d[\d,.]*\s*(?:TPD|TPH|MTPA|MW(?:p|h)?\s*(?:AC|DC)?|KW(?:p|h)?|KVA|MVA|HP)\b"
    r"|\bplant\s+(?:configuration|capacity)\b"
    r"|\b(?:installed|rated|aggregate|project|generation)\s+capacity\b"
    r"|\bcapacity\s+of\s+\d"
    r"|\b(?:MW|KW)\s*(?:AC|DC)\b", re.I)


def _about_scrub(v):
    """Drop whole sentences that describe the plant/project, keep the rest. A
    model-written section heading ('# ABOUT THE INSURED') is the report's own
    heading, never the section's text."""
    s = re.sub(r"^\s*(?:#{1,6}\s*)?(?i:about\s+the\s+insured)\s*[:\-]?\s*(?:\n|(?=[A-Z]))", "",
               str(v or ""))
    if not s.strip() or not _PROJECT_SENT_RE.search(s):
        return s
    out = []
    for para in s.split("\n"):
        # split on sentence ends, keeping the terminator with its sentence
        kept = [p for p in re.split(r"(?<=[.!?])\s+", para)
                if not _PROJECT_SENT_RE.search(p)]
        out.append(" ".join(kept).strip())
    return re.sub(r"\n{2,}", "\n", "\n".join(out)).strip()


# Phase 10: "BI – Yet to be ascertained" was appended by the pipeline, not read
# from a document. The writers are gone; this clears it from values already
# cached, at render time, so re-renders are clean too.
_BI_PLACEHOLDER_RE = re.compile(
    r"^[\s•➤]*BI\s*[-–—:]\s*Yet\s+to\s+be\s+ascertained\.?\s*$", re.I | re.M)


def _drop_bi_placeholder(v):
    s = str(v or "")
    if "ascertained" not in s.lower():
        return s
    s = _BI_PLACEHOLDER_RE.sub("", s)
    # the same sentence inline at the end of a paragraph
    s = re.sub(r"\s*BI\s*[-–—:]\s*Yet\s+to\s+be\s+ascertained\.?", "", s, flags=re.I)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _vary_we(v):
    """Retain natural voice and evidential attribution; quality checks only flag."""
    return str(v or "")


# Phase 9: "M/s" is a courtesy prefix for a trading/manufacturing entity — the
# Insured. An insurance company is named plainly. Same string can be either, so
# the rule is applied BY FIELD (entity role), never globally.
_MS_PREFIX_RE = re.compile(r"^\s*M\s*/\s*s\.?\s+", re.I)


def _strip_ms(v):
    """Drop a leading M/s from an insurer name (first line only — the rest of
    the value is the address block)."""
    s = str(v or "")
    if not s:
        return s
    head, sep, rest = s.partition("\n")
    return _MS_PREFIX_RE.sub("", head).strip() + sep + rest


# 35.7 — an insurer address is ADDRESS ONLY. Policy schedules and the website
# API carry the branch switchboard, fax, mail id and website in the same block;
# none of that belongs in the addressee of a survey report. Done
# deterministically (never by asking a model to rewrite an address): a line, or
# a comma segment, that OPENS with a contact label is dropped whole, and so is
# a bare e-mail address, URL or phone number. Building / street / locality /
# city / state / PIN / country are untouched.
_CONTACT_LBL = (r"(?:tele(?:phone)?|tel|phone|ph|mob(?:ile)?|cell|fax|"
                r"e-?\s?mail|mail\s*id|website|web|url|contact(?:\s*(?:no\.?|"
                r"number|person|details))?|helpline|customer\s*care|"
                r"toll[\s-]*free|alt(?:ernate|ernative)?|landline|"
                r"whatsapp|gstin|cin)")
_CONTACT_SEG_RE = re.compile(
    r"^\s*" + _CONTACT_LBL + r"\s*(?:nos?\.?|numbers?)?\s*[:.\-–]", re.I)
# A fragment left behind by an upstream line split ("1800 209 8888", "+91 22
# 6196 1323") is contact data too, even without its label. Ten or more digits,
# or a toll-free 1800 prefix — a six-digit PIN can never reach that, so postal
# codes and building/road numbers survive.
_PHONE_FRAG_RE = re.compile(r"^\s*\+?[\d][\d\s\-()]*\d\s*$")


def _is_phone_fragment(t):
    if not _PHONE_FRAG_RE.match(t):
        return False
    d = re.sub(r"\D", "", t)
    return len(d) >= 10 or d.startswith("1800")
_EMAIL_ONLY_RE = re.compile(r"^\s*[\w.+-]+@[\w.-]+\.\w{2,}\s*$")
_URL_ONLY_RE = re.compile(r"^\s*(?:https?://|www\.)\S+\s*$", re.I)
_PHONE_ONLY_RE = re.compile(r"^\s*\+?\d[\d\s\-()/]{7,}\s*$")


def _addr_only(v):
    """Strip contact information out of an address block, keep the address."""
    s = str(v or "")
    if not s.strip():
        return s
    out_lines = []
    for ln in s.split("\n"):
        segs = []
        for seg in ln.split(","):
            t = seg.strip()
            if not t:
                continue
            if (_CONTACT_SEG_RE.match(t) or _EMAIL_ONLY_RE.match(t)
                    or _URL_ONLY_RE.match(t) or _PHONE_ONLY_RE.match(t)
                    or _is_phone_fragment(t)):
                continue
            # a labelled contact sitting mid-line ("..., Tel: 022-6196 1323")
            t = re.sub(r"\s*\b" + _CONTACT_LBL + r"\s*(?:nos?\.?|numbers?)?\s*"
                       r"[:.\-–]\s*\S.*$", "", t, flags=re.I).strip(" ,;-")
            if not t:
                continue
            segs.append(t)
        joined = ", ".join(segs).strip(" ,;-")
        if joined:
            if ln.rstrip().endswith(",") and not joined.endswith(","):
                joined += ","
            out_lines.append(joined)
    return "\n".join(out_lines).strip() or s.split("\n")[0].strip()


# 35.9 — raw survey coordinates are field data, not report prose.
_LATLON_RE = re.compile(
    r"[\s,;(\-–—]*(?:and\s+)?(?:gps\s*)?(?:co-?ordinates?\s*[:\-–]?\s*)?"
    r"lat(?:itude)?\.?\s*[:\-]?\s*[-+]?[\d.°'\"NSns\s-]+"
    r"[,&/]?\s*(?:and\s+)?long?(?:itude)?\.?\s*[:\-]?\s*[-+]?[\d.°'\"EWew\s-]+\)?",
    re.I)
_COORD_LBL_RE = re.compile(
    r"[\s,;(\-–—]*(?:and\s+)?(?:gps\s*)?co-?ordinates?\s*[:\-–]?\s*", re.I)


def _drop_coords(v):
    s = str(v or "")
    if not re.search(r"co-?ordinate|latitude|\blat\b|\blong\b", s, re.I):
        return s
    s = _LATLON_RE.sub(" ", s)
    s = _COORD_LBL_RE.sub(" ", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.replace(" ,", ",").replace(" .", ".").strip(" ,;-")


# The appointment mail address is cited as "Vide", not "Email:" — house style.
# Render-time, so cached and document-derived values print it too.
def _vide(v):
    return re.sub(r"^\s*(?:e-?mail|mail)\s*:", "Vide:", str(v or ""),
                  flags=re.I | re.M)


# Occurrence of Loss & Observations carries NO annexure citations — it is what
# happened and what we saw, not a document index. Applied at RENDER time so
# narratives cached before this rule are cleaned too.
_ANNEX_CITE_STRIP_RE = re.compile(
    r"\s*(?:,\s*)?(?:as\s+)?(?:attached|recorded|referred\s+to|marked|"
    r"enclosed)?\s*(?:as|in|vide)?\s*"
    r"\(\s*(?:</?b>\s*)*Annexure\s*[:\-](?:[^()]|\([^()]*\))*\)", re.I)
_ANNEX_BARE_RE = re.compile(r"\s*(?:</?b>\s*)*\bAnnexure\s*[:\-]\s*[^\n).]*\)?", re.I)


def _strip_annexure_cites(v):
    if not v or "nnexure" not in str(v):
        return v
    s = _ANNEX_CITE_STRIP_RE.sub("", str(v))
    s = _ANNEX_BARE_RE.sub("", s)
    s = re.sub(r"\s+([.,;])", r"\1", s)
    s = re.sub(r"\(\s*\)", "", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _parse_dmy(s):
    """Tolerant date parse: dd/mm/yyyy, dd-mm-yy, '12 May 2025'. None on fail."""
    import datetime as _dt
    if not s:
        return None
    s = str(s)
    # ISO first: without it "2026-01-31" was read as 26-01-2031 (dd-mm-yy).
    m = re.search(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", s)
    if m:
        try:
            return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})(?!\d)", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        try:
            return _dt.date(y, mo, d)
        except ValueError:
            return None
    # '12 May 2025' and a schedule's own '01-JUL-25'
    m = re.search(r"(\d{1,2})\s*(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3,9})[,\s-]+(\d{4}|\d{2})(?!\d)", s)
    if m:
        y = int(m.group(3))
        y += 2000 if y < 100 else 0
        try:
            return _dt.datetime.strptime(
                f"{m.group(1)} {m.group(2)[:3].title()} {y}", "%d %b %Y").date()
        except ValueError:
            return None
    return None


def _dates_in(s):
    out = []
    for m in re.finditer(r"(?<!\d)\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)|(?<!\d)\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}(?!\d)"
                         r"|\d{1,2}\s*(?:st|nd|rd|th)?[\s-]+[A-Za-z]{3,9}[,\s-]+(?:\d{4}|\d{2})(?!\d)",
                         str(s or "")):
        d = _parse_dmy(m.group(0))
        if d:
            out.append(d)
    return out


# Rule 2 (EAR commissioning validation): for Erection All Risk policies the
# claim/no-claim conclusion is derived from commissioning date vs policy period
# vs date of loss — deterministic, no AI — and appended BOLD as the LAST point
# of Observation and Findings. FSR only; ILA must never carry this phrase.
def _ear_claim_note(raw, report_type, sub_type=""):
    if (report_type or "").upper() != "FSR":
        return ""
    pol = str(raw.get("type_of_policy", "") or "")
    if not (re.search(r"erection|\bEAR\b|E\.A\.R", pol, re.I)
            or (sub_type or "").lower().startswith("erect")):
        return ""
    dol = _parse_dmy(raw.get("date_of_loss", ""))
    period = _dates_in(raw.get("policy_period", ""))
    p_start = period[0] if period else None
    p_end = period[-1] if len(period) >= 2 else None
    # Commissioning-date key by sub_type — never read the solar/wtg keys for
    # an Erection case (they can carry cross-subtype garbage from prefetch).
    st = (sub_type or "").lower()
    if st.startswith("solar"):
        _ckeys = ("solar_commissioning_date", "commissioning_date")
    elif st.startswith("wtg"):
        _ckeys = ("wtg_commissioning_date", "commissioning_date")
    else:
        _ckeys = ("erection_commissioning_date", "commissioning_date")
    cdate = None
    for k in _ckeys:
        cdate = _parse_dmy(raw.get(k, ""))
        if cdate:
            break
    lead = ("As per the terms and conditions of the Erection All Risk Policy "
            "and on verification of the policy period and the commissioning "
            "status of the project, ")
    if dol and p_end and dol > p_end:
        return ("<b>" + lead + "the loss occurred after the expiry of the "
                "policy period; we hereby issue this report as a NO CLAIM.</b>")
    if cdate and p_start and p_end and p_start <= cdate <= p_end and (dol is None or dol >= cdate):
        return ("<b>" + lead + "the project stood commissioned within the "
                "policy period prior to the date of loss and the erection "
                "cover had accordingly ceased; we hereby issue this report "
                "as a NO CLAIM.</b>")
    if cdate and p_end and cdate > p_end:
        return ("<b>" + lead + "the project had not been commissioned as on "
                "the date of loss and remained under erection during the "
                "policy period; we hereby consider the claim as admissible "
                "under the policy.</b>")
    return ""


# Machine payloads carried as strings, not prose. `_strip_md`'s markdown rule
# `_{1,2}(.*?)_{1,2}` eats the underscores out of JSON keys — `sl_no` became
# `slno`, `value_kind` became `valuekind` and `applies_to_loss` became
# `appliestoloss`, which silently disabled the Sum Insured relevance filter,
# the section-heading detection and the source filenames. These keys are read
# back with json.loads, never printed, so no text normalisation belongs on them.
_JSON_PAYLOAD_KEYS = {"si_ai_rows", "_si_deleted_keys", "_clause_candidates",
                      "_fire_book_count", "_narrative_status",
                      "clause_selections",
                      # Fire ILA structured data (repo_fill / repo_narrative)
                      "fire_si_rows", "fire_excess_rows", "fire_property_definitions",
                      "fire_claimed_contents", "fire_semantic", "_fire_candidates",
                      "fire_covered_items", "fire_spec_conflicts", "_fire_seed",
                      "fire_statement", "fire_construction_facts", "fire_newspaper_police_facts",
                      # the affected-items TABLE (both departments, affected_items.py)
                      "affected_items_rows", "_party_candidates", "_claim_resolution",
                      "_policy_selection", "_policy_identity",
                      # POLICY_ENGINE=v2: the surveyor-only derivation and the
                      # applicable-limits block data (never money-formatted)
                      "_policy_derivation", "policy_applicable_limits",
                      # the fact ledger, its lifecycle gates and the typed source
                      # facts: machine records, never human text to format
                      "_canonical_fact_ledger", "_lifecycle_gates", "_fact_dispositions",
                      "policy_excess_candidates", "_event_facts", "_amount_facts",
                      # the policy's own particulars (policy_particulars.py)
                      "policy_particulars",
                      # the Fire ILA's read-time evidence and the statement review
                      # (repo_fill.fire_read_evidence, statement_fidelity)
                      "fire_item_rows_source", "_statement_detected", "_appointment_evidence",
                      "_incident_locations", "_claim_bill_check", "_statement_approval",
                      "_statement_review", "_affected_items_issues",
                      # the Fire evidence package and the consistency findings (fire_evidence)
                      "_fire_evidence_package", "_narrative_consistency",
                      # claim-list rows left in another language (repo_fill.untranslated_item_rows),
                      # and what the English backstop dropped (_apply_fmt's `removed`, Fire ILA)
                      "_untranslated_item_rows", "_english_removed",
                      # the Fire source review, equipment evidence and property schedule
                      # (fire_source_review / fire_coverage): a formatted list is unreadable
                      # and its Release Review findings vanish
                      "_fire_source_review_notes", "_fire_equipment_evidence", "_fire_property_schedule", "_order_amounts",
                      # the case's survey visits (survey_visits, a derived fact) and the
                      # common narrative's evidence basis (report_prefetch)
                      "_survey_visits", "_common_narrative_basis",
                      # the Bajaj General Fire FSR's tables and records (fire_fsr): read back
                      # cell by cell, never formatted as prose
                      "bfsr_si_rows", "bfsr_var_rows", "bfsr_adjustment_rows", "bfsr_adjustment_headers",
                      "fsr_water_level_facts", "_fsr_bank_candidates", "_fsr_documents",
                      "_fsr_enclosure_suggestions", "_fsr_enclosure_basis"}


# ── Report style: source soft wraps + casing (report_text) ───────────────────
# PROSE keys: sentence case where a sentence shouts, source visual wraps joined
# (paragraphs / list items kept). ITEM keys: Smart Title Case of a shouting line.
# Applied wherever the Builder is handed fields (_with_regarding_full) AND at
# generation (_apply_fmt, after the manual edits), so SCREEN == REPORT and a
# manual edit is normalised for spacing / casing only. Idempotent. Never on a
# name, an address, a date, an amount, an identifier or a JSON payload.
_STYLE_PROSE_KEYS = frozenset((
    "preamble", "about_the_insured", "item_description", "page1_survey_brief",
    "project_description", "incident_in_brief", "cause_of_loss", "our_observations",
    "nature_extent_of_damage", "observation_and_findings", "ila_occurrence",
    "pp_cause_of_loss", "pp_policy_validity", "pp_place_risk_location",
    "pp_property_covered", "pp_risk_occupancy", "pp_insurable_interest",
    "basis_of_reserve", "fire_circumstances", "fire_nature_extent", "fire_observations",
    "fire_observations_final", "fire_pp_cause", "fire_preamble", "fire_pp_validity",
    "fire_pp_place", "fire_pp_property", "fire_pp_occupancy", "fire_pp_interest",
    "fire_insured_claim", "fire_provision_text", "fire_status",
    "fire_construction", "fire_newspaper_police_report",
    # the Bajaj General Fire FSR's own model-written entries
    "fsr_nature_of_business", "fsr_water_level")) | _EXCESS_KEYS
# fire_affected_items is not here: its untouched value is composed from the
# styled item keys, and an edited one is the surveyor's reading, printed as typed.
_STYLE_ITEM_KEYS = frozenset(("affected_item_name", "affected_items_specification"))
# Testimony: only OCR whitespace / visual wraps are touched -- no casing, no
# money or date rewriting, no list re-marking (repo_narrative._statement_text).
# Every maker's statement text (fire_eyewitness, fire_eyewitness_2, ...) is one.
_VERBATIM_KEYS = frozenset(("fire_eyewitness",))


def _is_verbatim(k: str) -> bool:
    from backend.rag.statement_fidelity import is_text_key
    return k in _VERBATIM_KEYS or is_text_key(k)


def _style_value(k: str, v):
    if not isinstance(v, str) or not v.strip():
        return v
    if _is_verbatim(k):
        return collapse_source_soft_wraps(v)
    if k in _STYLE_PROSE_KEYS:
        out = style_prose(collapse_source_soft_wraps(v), keep=_STYLE_KEEP.get())
        # Fire ILA prose: a shouted address / name SEGMENT inside a mixed-case sentence
        # takes natural capitalisation too (report_text.deshout_segments); other report
        # families keep the whole-sentence rule only
        return deshout_segments(out, keep=_STYLE_KEEP.get()) if k.startswith("fire_") else out
    if k in _STYLE_ITEM_KEYS:
        return "\n".join(smart_title(ln, keep=_STYLE_KEEP.get())
                         for ln in collapse_source_soft_wraps(v).split("\n"))
    return v


# The case's own proper phrases, restored in their own casing inside a shouting
# sentence (set per call by _report_style_fields from the fields themselves).
_STYLE_KEEP = ContextVar('report_style_keep', default=())


def _report_style_fields(fields: Dict[str, Any], as_typed=()) -> Dict[str, Any]:
    """`fields` with the report style applied to its prose / item keys (in place)."""
    keep = []
    for k in ("insured_name", "insurer_name", "insured", "insurer"):
        nm = str(fields.get(k) or "").split("\n")[0].strip()
        nm = re.sub(r"^M/s\.?\s*", "", nm, flags=re.I).strip()
        if nm and not is_shouting(nm):
            keep.append(nm)
    _STYLE_KEEP.set(tuple(keep))
    for k in list(fields):
        if k in as_typed:
            continue          # the surveyor's own text prints as typed
        if k in _STYLE_PROSE_KEYS and isinstance(fields[k], str):
            # a body never repeats its renderer's heading; prose dates dd-mm-yyyy
            fields[k] = _norm_dates(strip_heading_for(k, fields[k]))
        if k in _STYLE_PROSE_KEYS or k in _STYLE_ITEM_KEYS or _is_verbatim(k):
            fields[k] = _style_value(k, fields[k])
    return fields


def _apply_fmt(fields, as_typed=(), removed=None):
    """`removed` (Fire ILA, a dict): every source-language piece the English backstop
    (_gc) drops from a report value is recorded under its key -- the report-language
    check names it (fire_evidence.language_check), so nothing is lost silently -- and a
    JSON record carrying another script (the guard's support record, the survey
    attendees) is normalised cell by cell: the backstop over its text as one line broke
    it. Without `removed` (every other report family) nothing changes."""
    _report_style_fields(fields, as_typed)
    for k,v in list(fields.items()):
        if not v: continue
        if k in _JSON_PAYLOAD_KEYS or _is_verbatim(k): continue
        if removed is not None and has_non_english(v):
            if _JSON_OBJECT_TEXT_RE.match(str(v)):
                fields[k] = _gc_payload(v)
                continue
            _rm = english_split(str(v))[1]
            if _rm and not str(k).startswith("_"):
                removed.setdefault(k, []).extend(_rm)
        v = _strip_md(_fix_spacing(str(v)))
        # Fix "Mid-\nnight" in policy period, remove leading "From "
        if k == "policy_period":
            v = re.sub(r"Mid-\s*\n?\s*night","Midnight",v,flags=re.I)
            v = re.sub(r"^From\s+","",v,flags=re.I)
            v = re.sub(r"\s+"," ",v).strip()
        # Fix truncated policy excess
        if k == "policy_excess":
            if v.endswith("minim-"):
                v = re.sub(r"minim-$", "minimum", v)
        if k in _AMOUNT_KEYS:
            v = re.sub(r"^[■□▪▫●○◆◇I]+(?=\d)", "", v).strip()  # strip OCR garbage
            # ONE money formatter (backend/rag/report_text.fmt_money): Indian
            # grouping, "Rs. " prefix, no ₹/INR, no stray .00. Prose is not
            # prefixed as a whole — the marked figures inside it are normalised.
            v = fmt_money(v)
        elif k in _NAME_KEYS:
            v = _fmt_name(v)
        else:
            # Any other field may still quote an amount mid-sentence.
            v = money_in_text(v)
        # Project capacity: add MW if bare number
        if k == "solar_project_capacity" and re.match(r"^\d+$", v.strip()):
            v = v.strip() + " MW"
        fields[k] = v
    return fields

FIRE_LANG_REMOVED_KEY = "_english_removed"


def _fire_fmt(fields, as_typed=()):
    """_apply_fmt for the Fire ILA: what the English backstop drops from a value is kept
    under FIRE_LANG_REMOVED_KEY ({key: {fp, pieces}}, surveyor-only, never printed), so the
    report-language check names it -- the Builder showed that text, the report would lose
    it silently. A record the saved report carries forward (_saved_narrative) stays while
    its value is still the one it was dropped from (`fp`); an edit or a new narrative of
    that value retires it."""
    prior = fields.get(FIRE_LANG_REMOVED_KEY)
    try:
        prior = json.loads(prior) if isinstance(prior, str) and prior.strip() else prior
    except ValueError:
        prior = None
    fresh: Dict[str, list] = {}
    out = _apply_fmt(fields, as_typed, removed=fresh)
    rec = {k: v for k, v in (prior.items() if isinstance(prior, dict) else ())
           if isinstance(v, dict) and k not in fresh and v.get("fp") == _fire_fp(out.get(k))}
    rec.update({k: {"fp": _fire_fp(out.get(k)), "pieces": p} for k, p in fresh.items()})
    if rec:
        out[FIRE_LANG_REMOVED_KEY] = json.dumps(rec, ensure_ascii=False)
    else:
        out.pop(FIRE_LANG_REMOVED_KEY, None)
    return out


# A required field can be satisfied by a differently-named store. The Sum
# Insured is the live case: `sum_insured_table` is required and is what both
# renderers key on, but the actual figures live in `si_ai_rows` (or, on legacy
# reports, the flat `sum_insured_*` keys) — so completeness reported the Sum
# Insured missing on EVERY report ever scored. Nothing else aliases today.
_REQ_ALIASES = {
    "sum_insured_table": ("si_ai_rows", "sum_insured_total", "sum_insured_item",
                          "sum_insured_md_fire", "sum_insured_md_mb",
                          "sum_insured_bi_fire", "sum_insured_bi_mb"),
}


def _field_present(fields, key) -> bool:
    if str(fields.get(key, "") or "").strip():
        return True
    return any(str(fields.get(a, "") or "").strip()
               for a in _REQ_ALIASES.get(key, ()))


def _compute_completeness(fields, schema):
    """Score the required fields, and report POLICY PARTICULARS explicitly.

    U-10: "POLICY PARTICULARS" is the report's largest section and was in no
    schema at all, so this function scored a report without ever checking a
    policy value. Its fields are registered now (report_schema.
    SECTION_POLICY_PARTICULARS). They stay OPTIONAL — a policy with no
    warranties is complete without them — so their coverage is reported beside
    the score instead of being folded into it, where an absent category would
    read as a defect.
    """
    from backend.rag.report_schema import (get_required_fields, get_sections,
                                           POLICY_PARTICULAR_KEYS)
    req = get_required_fields(schema)
    miss = [k for k in req if not _field_present(fields, k)]

    sections = {}
    for sec_name, fdefs in get_sections(schema).items():
        keys = [f.key for f in fdefs]
        absent = [k for k in keys if not _field_present(fields, k)]
        sections[sec_name] = {"total": len(keys),
                              "present": len(keys) - len(absent),
                              "missing": absent}

    pp_present, pp_absent = [], []
    for label, key in POLICY_PARTICULAR_KEYS:
        (pp_present if _field_present(fields, key) else pp_absent).append(label)

    return {"score": round((len(req) - len(miss)) / max(len(req), 1) * 100, 1),
            "missing": miss, "total": len(req),
            "sections": sections,
            "policy_particulars": {
                "present": pp_present, "absent": pp_absent,
                "score": round(len(pp_present) / max(len(POLICY_PARTICULAR_KEYS), 1) * 100, 1),
            }}

# ═══ FIRE ILA — the report model (department Fire, report type ILA) ══════════
# ONE deterministic composer, no model call. It reads the report fields the
# pipeline already holds and returns the whole Fire ILA — page 1, every section
# in order — plus a field-level provenance record. Both renderers print THIS
# persisted model for canonical snapshots. Legacy reports compose once inside
# an isolated render copy, which keeps PDF and DOCX on the same factual model.
#
# Missing data, one convention for the whole report:
#   FIRE_USER_FILL  a value the surveyor supplies or confirms (survey date,
#                   provision, reserve, insurable interest, the LOR date, a
#                   section with no evidence, a sum insured nothing judged
#                   applicable). Inside a sentence it prints as a bracketed
#                   slot. Both renderers print it in RED (FIRE_USER_FILL_RE).
#   FIRE_NOT_FOUND  neither the policy nor any other document establishes the
#                   value (occupancy / type of shop).
#   omitted         an evidence-dependent section with nothing to say (no
#                   eyewitness statement) is left out, not filled in.
FIRE_USER_FILL = "To Be Filled By User"
FIRE_NOT_FOUND = "Not found in the document."
FIRE_EXCESS_NOT_EVIDENCED = "Not evidenced in the supplied policy documents."
# The policy records several excess provisions and none was decided for this loss:
# the EXCESS row says so -- no provision is picked to fill it. The recorded
# provisions stay in the Report Builder and the audit; they are not printed as a
# row of their own in the Fire ILA.
FIRE_EXCESS_UNDECIDED = ("The applicability of the excess provisions recorded in the policy to this "
                         "loss requires confirmation.")
# A provision the applicability engine selected while the peril or the place of loss
# is under reconciliation: printed, with its applicability left open.
FIRE_EXCESS_CONDITIONAL = ("Its applicability to this loss is subject to confirmation of the peril "
                           "and the place of loss.")
# A provision was selected while the policy ALSO prints an undecided provision with no
# scope (on its face, every claim): both are stated, neither is silently adopted.
FIRE_EXCESS_WHICH = ("The policy records each of the above provisions; which of them applies to this loss "
                     "requires confirmation.")
# The schedule states one total only (no item-wise / location-wise Sum Insured).
FIRE_SI_TOTAL_ONLY = ("The policy schedule states only a total Sum Insured{scope}; no item-wise or location-wise "
                      "Sum Insured is stated in the documents on record. The Sum Insured applicable to the "
                      "affected property requires confirmation.")
# LOSS CLAIMED with no supported formal claim figure: a status, never an amount.
FIRE_LOSS_CLAIMED_AWAITED = "Awaited (a formal claim is recorded as requested from the insured)"
FIRE_LOSS_CLAIMED_NONE = "Not yet established from the documents on record"
FIRE_SI_RECORDED = "Applicability of these recorded values to this loss requires confirmation."
# The schedule's figures are the policy's OVERALL sums insured, its locations listed in an
# annexure: the affected location's own sum insured is never taken from them.
FIRE_SI_LOCATION = ("Requires confirmation from the location annexure to the policy; the figures above "
                    "are the policy's overall sums insured.")
# The applicable values the policy records are LIMITS of indemnity (any one
# accident / any one year / liability), not sums insured: no total is stated.
FIRE_TOTAL_SI_LIMITS = ("The policy records limits of indemnity for this cover, not a total "
                        "insured amount; see the values below.")
_FIRE_SLOT = f"[{FIRE_USER_FILL}]"
FIRE_USER_FILL_RE = re.compile(r"\[?To Be Filled By User\]?", re.I)
FIRE_USER_FILL_HEX = "#C00000"
FIRE_LOR_STATUS = ("We have shared our List of preliminary required documents (LOR) "
                   "with the insured vide email dated {date} and the same are yet "
                   "to be submitted by the insured.")
# PROVISION AMOUNT: one standard sentence, exactly as instructed; its only variable is
# the surveyor's reserve ('Rs. ' + the red slot while none is entered).
FIRE_PROVISION_TEXT = ("Based on our physical inspection and preliminary verification, the underwriters "
                       "are advised to maintain a precautionary reserve of {amount} at this stage, subject "
                       "to the policy terms and revision on receipt of the required documents.")
# The DECLARATION closes the report body (STATUS -> DECLARATION -> sign-off ->
# PHOTOGRAPHS): fixed AKG wording, two paragraphs, printed exactly as written -- never
# sent to a model, never restyled, never removed by a Builder section or field edit.
FIRE_DECLARATION_TITLE = "DECLARATION:"   # the heading exactly as instructed
FIRE_DECLARATION = (
    "We hereby declare that the claims undertaken by “M/s AKG Insurance Surveyors & Loss Assessors "
    "Pvt. Ltd.” are managed in compliance with the Regulation as amended by the Authority. We confirm "
    "that all core activities pertaining to claims management including physical survey and loss "
    "assessment are managed by authorized Surveyors and Loss Assessors, duly licensed by IRDAI. However, "
    "where necessary, relevant expertise and/or resources are engaged by the entity to manage "
    "professional delivery of services as per the duties and responsibilities of SLA, laid down by the "
    "Regulator.",
    "This report is issued without prejudice and is subject to terms and condition of the subject policy "
    "of Insurance issued to and held by the Insured and reserving our rights to alter/amend unintended "
    "error, if any.")
# The estimated / intimated loss is not a quantified claim: only a claim bill or
# claim form amount is printed as LOSS CLAIMED.
FIRE_EST_LOSS_LABEL = "ESTIMATED LOSS (AS INTIMATED)"
# SCREEN == REPORT for the Fire ILA. These editor keys hold values the
# composer DERIVES from other fields. The Report Builder is handed the composed
# value (fire_builder_fields) with a fingerprint of it in `_fire_seed`. At
# generation an UNCHANGED value is recomposed from the current facts -- so a
# corrected date or a deleted Sum Insured row still flows through -- and an
# EDITED one prints verbatim. Fire-only keys: the Engineering pp_* / preamble /
# status fields are never written by the Fire profile.
FIRE_DERIVED_KEYS = ("fire_affected_items", "fire_type_of_shop", "fire_total_sum_insured",
                     "fire_preamble", "fire_observations_final", "fire_pp_validity",
                     "fire_pp_place", "fire_pp_property", "fire_pp_occupancy",
                     "fire_pp_interest", "fire_insured_claim", "fire_provision_text",
                     "fire_status", "fire_related_policies", "affected_items_rows")
# Data keys the editor shows as the report prints them (display form).
_FIRE_SHOWN_DATA_KEYS = ("fire_loss_location", "fire_survey_location", "fire_risk_location")
# THE Fire ILA section order (the approved AKG ILA layout): Claim Details, Preamble, Policy
# Particulars, About the Insured, Construction, Circumstances, the statement, Newspaper Cutting /
# Police Report, Nature & Extent, Observations, Policy Purview, Insured's Claim, Provision, Status
# -- then the DECLARATION and the photographs. The composer sorts by it, both renderers print the
# model as sorted, and the Report Builder's sections mirror it (frontend schema).
FIRE_SECTION_ORDER = ("claim_details", "preamble", "policy_particulars", "about", "construction",
                      "circumstances", "eyewitness", "newspaper_police", "nature", "observations",
                      "purview", "insured_claim", "provision", "status")


def _fire_fp(v) -> str:
    """Fingerprint that formatting (_apply_fmt / _gc: spacing, list markers,
    markup, money grouping) cannot change -- only an edit of the words can.
    A JSON payload (the Builder's table) is read cell by cell (_gc_payload)."""
    return re.sub(r"[\W_]+", "", _gc_payload(v) if _JSON_OBJECT_TEXT_RE.match(str(v or "")) else _gc(v)).lower()


# A policy "occupancy" that names nothing.
_FIRE_OCC_BLANK_RE = re.compile(r"^(?:others?|n\.?\s?a\.?|nil|none|-+|not\s+"
                                r"(?:stated|applicable|mentioned|found.*))$", re.I)
FIRE_ILA_TITLE = "IMMEDIATE LOSS ADVICE REPORT"
FIRE_ILA_SUBTITLE = "(ISSUED WITHOUT PREJUDICE)"
_FIRE_PP_INTRO = ("The relevant details of the Policy of Insurance procured by "
                  "the Insured are provided as under:")
_FIRE_PREAMBLE_P3 = ("Based on our inspection, preliminary verification, and "
                     "discussions held during the survey, we hereby submit this "
                     "Immediate Loss Advice Report (ILA).")
# No physical damage evidenced (theft / cash / missing property), or the kind
# of loss not established: nothing claims damage was inspected or photographed.
_FIRE_PREAMBLE_P3_NONPHYS = ("Based on our survey, preliminary verification, and "
                             "discussions held during the survey, we hereby submit this "
                             "Immediate Loss Advice Report (ILA).")

# The data-source matrix: every Fire ILA value, where it comes from, and how.
FIRE_SOURCE_MAP = [
    # (report value, source class, source / rule)
    ("Ref. No.",                 "API",           "jobNo"),
    ("Insurers' Claim No.",      "API",           "insuranceClaimNo; else the claim number the correspondence pairs with THIS policy number (policy_particulars); 'Awaited' is a display fallback only"),
    ("Insurer name + address",   "API",           "insurerName + insAdd; policy issuing office when the API has no address; page markers / policy wording never an address"),
    ("Insured name + address",   "API",           "insuredName + insuredAddress; the name ends at its legal form; a document supplies the address only when the API has none"),
    ("Policy type / number",     "API",           "policyType / policyNo"),
    ("Period of insurance",      "POLICY",        "the policy schedule's own period when the schedule is the printed policy number; else policyFrom / policyTo (API). A difference is a FACT_CONFLICT"),
    ("Date of loss",             "API",           "dateLoss"),
    ("Date of intimation",       "API",           "intimationDate"),
    ("Date of survey",           "API",           "surveyDate (else survey notes) -- every survey day, printed as the case record states it (nothing appended)"),
    ("Place of loss",            "API",           "lossAddress (else claim documents); a loss address that is where the survey was held is replaced by the claim documents' place of loss"),
    ("Survey location",          "CLAIM DOCUMENT","where the survey was held, only when it is not the place of loss"),
    ("Cause of loss (claim)",    "API",           "causeLoss, one line"),
    ("Loss claimed",             "API",           "estimatedLoss (md_intimated_loss) as the case record states it; none -> the supported formal claim (claim_bill_amount, named for review); neither -> To Be Filled By User. Never an OCR, model or computed figure"),
    ("Statement given by",       "CLAIM DOCUMENT","the author the statement itself records (statement_by); the survey contact (held_in_presence_of) only when the statement names that person; never intematePerson"),
    ("LOR date (status)",        "API",           "lorDate (or the LOR date the surveyor enters); none -> the red slot in the standard sentence"),
    ("Type of shop",             "POLICY",        "occupancy printed in the policy; else the insured's business as the documents state it (1-3 words)"),
    ("Risk location",            "POLICY",        "risk location printed in the policy schedule"),
    ("Sum insured rows",         "POLICY",        "applicable rows (explicit verdict); none -> the schedule's own items, read from the table geometry and accepted only when they add up to the printed total"),
    ("Excess",                   "POLICY",        "applicable excess rows; none -> the policy's own deductible clause as printed (grounded native read)"),
    ("Property definition",      "POLICY",        "the policy's own definition of the insured category"),
    ("Property (item covered)",  "POLICY",        "insured item the policy lists, matched to the claim documents by identifier"),
    ("Affected items",           "CLAIM DOCUMENT","item name + specification (same logic as Engineering)"),
    ("Stock figures",            "CLAIM DOCUMENT","stock statement: total / damaged / safe"),
    ("Claimed contents",         "CLAIM DOCUMENT","claim letter / bill, never the policy"),
    ("Time of loss",             "CLAIM DOCUMENT","statement / survey notes / fire report"),
    ("About the insured",        "LLM",           "common narrative, generated once per case"),
    ("Circumstances of loss",    "LLM",           "fire_circumstances (claim documents only)"),
    ("Construction",             "LLM",           "fire_construction from the construction passages located in every active document (the policy schedule included); each fact grounded on its own quote (fire_construction_facts); documentary description vs our survey observation; blank when none is located"),
    ("Eyewitness statement",     "CLAIM DOCUMENT","fire_statement record: the COMPLETE statement (English source verbatim, else its complete English translation), never a summary; section omitted when there is none"),
    ("Newspaper cutting / police report", "LLM",  "fire_newspaper_police_report from the media / police passages located in every active document (a JIR / MOM / statement quoting one included); each record grounded on its own quote (fire_newspaper_police_facts); media and police apart, attributed; blank when none is located"),
    ("Nature & extent",          "LLM",           "fire_nature_extent"),
    ("Observations (bullets)",   "LLM",           "fire_observations"),
    ("Purview: cause of loss",   "LLM",           "fire_pp_cause"),
    ("Premises / use / business / property match / occupancy conformity",
                                 "LLM",           "fire_semantic (judged against structured policy facts)"),
    ("Total sum insured",        "POLICY",        "the policy's own printed total (in words AND digits, or a grounded native total); else the sum of printed rows"),
    ("Related policies",         "POLICY",        "every other policy supplied with / named for this loss: its own number, claim, period, Sum Insured -- never added to the primary's; a duplicated cover flagged as possible concurrent cover"),
    ("Policy validity",          "DETERMINISTIC", "date of loss vs the policy schedule's period (repo_fill.apply_policy_identity); UNRESOLVED, with the evidence required, when a different policy reference or period conflicts"),
    ("Risk location match",      "DETERMINISTIC", "loc_match.location_match"),
    ("Time of day",              "DETERMINISTIC", "hour of the time of loss"),
    ("Stock comparison bullet",  "DETERMINISTIC", "stock statement figures, only when stated"),
    ("Differing ratings bullet", "DETERMINISTIC", "item ratings the documents state differently, each with its source; a reading the same document's digital text disproves, or a rating the surveyor typed into Affected Items, settles that document's value"),
    ("Report Builder edits",     "USER",          "a derived value the surveyor changed prints verbatim; an untouched one is recomposed from the current facts (_fire_seed)"),
    ("Insured's claim / Provision / Status sentences", "DETERMINISTIC", "fixed templates, interpolated"),
    ("Preamble P2/P3, headings, labels", "STATIC",    "fixed report wording"),
    ("Status",                   "DETERMINISTIC", "the one standard LOR sentence + the LOR date (else the red slot); documents recorded as collected / not available -> STATUS_TEMPLATE_REVIEW"),
    ("Declaration",              "STATIC",        "fixed AKG declaration, two paragraphs, after STATUS and before PHOTOGRAPHS"),
    ("Provision amount",         "STATIC",        "To Be Filled By User (printed red) until the surveyor enters a reserve"),
    ("Insurable interest",       "POLICY",        "the insured named on the policy + the schedule's interests; ownership never asserted, property of others named for confirmation; no policy facts -> To Be Filled By User"),
]


def _fire_source(prov: dict, key: str):
    """(source, source_document, deterministic_or_llm, evidence) of a field."""
    p = (prov or {}).get(key) or {}
    s = str(p.get("source") or "")
    pages = str(p.get("pages") or "")
    if s in ("website_api", "api"):
        return "API", "_api_fields.json", "api", ""
    if s == "repo:policy_structure":
        return ("POLICY", "structured Fire policy extraction (one read)",
                "llm_extraction+deterministic_selection", "")
    if s == "repo:multi":
        return "CLAIM DOCUMENT", "several claim documents", "deterministic", ""
    if s.startswith("repo:"):
        return ("DOCUMENT", s[5:], "llm_extraction_verbatim",
                f"pages {pages}" if pages else "")
    if s in ("manual", "user_saved"):
        return "USER", "Report Builder edit", "user_edit", ""
    if s.endswith("_narrative") or s.endswith("_saved"):
        return ("LLM", "claim documents (policy text excluded)", "llm_narrative", "")
    if s == "field_cache":
        return "CACHE", "field cache (earlier run of this case)", "cached", ""
    return (s or "missing"), "", (s or "missing"), ""


def _fire_json(raw: dict, key: str):
    try:
        return json.loads(raw.get(key) or "null")
    except (ValueError, TypeError):
        return None


def _fire_date(v) -> str:
    """dd-mm-yyyy of the first date in `v`; a date-like reading or a short placeholder as
    written; anything else (an address, a paragraph) is no date: the red slot."""
    d = _parse_dmy(v)
    if d:
        return d.strftime("%d-%m-%Y")
    t = _norm_dates(_gc(v).split("\n")[0].strip())
    return t if not t or not_a_date(t) is False else FIRE_USER_FILL


_MONTH_WORD_RE = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b", re.I)
_DATE_PLACEHOLDER_RE = re.compile(r"^(?:awaited|not\s+(?:stated|available|known|recorded|applicable)|n\.?\s?a\.?|"
                                  r"nil|pending|to\s+be\s+(?:filled|confirmed|advised)(?:\s+by\s+user)?|"
                                  r"requires\s+confirmation|-+)\.?$", re.I)


def not_a_date(v) -> bool:
    """True when a DATE field's value is neither a date, a date-like reading (a month with a
    year, '2026') nor a short placeholder -- an address, a paragraph or a description."""
    t = re.sub(r"\s+", " ", str(v or "")).strip()
    if not t or _parse_dmy(t) or _DATE_PLACEHOLDER_RE.match(t) or t == FIRE_USER_FILL:
        return False
    words = re.findall(r"[A-Za-z]+", t)
    if len(t) <= 30 and (_MONTH_WORD_RE.search(t) or re.fullmatch(r"\d{4}", t)) and len(words) <= 4:
        return False
    return True


# "02/03-Oct-2026", "2 & 3 Oct 2026": several days written against ONE month name
_DAY_LIST_RE = re.compile(r"\b(\d{1,2})((?:\s*(?:/|,|&|and)\s*\d{1,2})+)\s*[-/ ]?\s*"
                          r"([A-Za-z]{3,9})[-/ ,]*\s*(\d{4})\b", re.I)


def _fire_day_lists(v) -> str:
    """`v` with every day list against one month name written out as dates."""
    return _DAY_LIST_RE.sub(lambda m: ", ".join(
        "%s %s %s" % (d, m.group(3), m.group(4))
        for d in [m.group(1)] + re.findall(r"\d{1,2}", m.group(2))), str(v or ""))


def _fire_date_list(v) -> List[Any]:
    """The distinct dates of `v` (day lists expanded), in the order written."""
    ds: List[Any] = []
    for d in _dates_in(_fire_day_lists(v)):
        if d not in ds:
            ds.append(d)
    return ds


def _fire_dates(v) -> str:
    """Every distinct date in `v`, dd-mm-yyyy, in the order written: a survey held on
    three days prints all three ('05-03-2026, 06-03-2026 & 07-03-2026'), never the
    first alone; days written against one month name ('05/06-Mar-2026') are each a
    date; a range ('05-03-2026 to 07-03-2026') stays a range. One date (or none)
    reads exactly as _fire_date."""
    s = _fire_day_lists(v)
    ds = _fire_date_list(s)
    if len(ds) <= 1:
        return _fire_date(s)
    fm = [d.strftime("%d-%m-%Y") for d in ds]
    if len(fm) == 2 and re.search(r"\b(?:to|till|until)\b|–", s, re.I):
        return fm[0] + " to " + fm[1]
    return ", ".join(fm[:-1]) + " & " + fm[-1]


_FIRE_HDR_BLANK_RE = re.compile(r"^(?:awaited|n\.?\s?a\.?|nil|none|null|-+|to be filled by user)$", re.I)


def report_claim_no(raw: Dict[str, Any], prov: Optional[Dict[str, Any]] = None,
                    hdr: Optional[dict] = None, api_first: bool = False) -> Tuple[str, Dict[str, Any]]:
    """(the insurers' claim number this report prints, the resolution) -- ONE rule
    for every department and both renderers. The surveyor's own value (a header
    override, or a Builder edit / candidate selection: manual provenance) wins;
    otherwise policy_particulars.claim_resolution over the claim correspondence's
    pairings and the case record, for THIS policy. '' = none settled (a conflict
    leaves the selection to the surveyor).
    `api_first` (the Fire ILA's API display precedence): a present case-record claim
    number is displayed -- before any header echo or Builder value, and whatever a
    document pairs with the policy (CLAIM_API_DISPLAYED names it); only an authorized
    override record (api_override) prints another. With no API value the rule above."""
    from backend.rag import policy_particulars as _ppm
    prov = prov or {}
    api_c = api_value(raw, prov, "insurer_claim_no") if api_first else ""
    if api_c:
        ov = api_override(raw, "insurer_claim_no", api_c)
        if ov:
            return _gc(ov["value"]).strip(), {
                "status": "authorized_override", "claim_no": _gc(ov["value"]).strip(),
                "basis": "authorized override of the case record's %s (%s, by %s, %s)" % (
                    api_c, ov.get("basis"), ov.get("by"), ov.get("at")), "candidates": []}
    sel = "" if api_c else _fire_hdr(hdr or {}, "insurer_claim_no")
    if sel:
        return sel, {"status": "selected", "claim_no": sel, "basis": "header override", "candidates": []}
    rawv = api_c or _gc(raw.get("insurer_claim_no")).strip()
    rawv = "" if _FIRE_HDR_BLANK_RE.match(rawv) else rawv
    src = "website_api" if api_c else str((prov.get("insurer_claim_no") or {}).get("source") or "")
    if rawv and src in ("manual", "user", "user_saved"):
        return rawv, {"status": "selected", "claim_no": rawv, "basis": "selected by the surveyor",
                      "candidates": []}
    pp = _ppm.loads(raw.get(_ppm.PARTICULARS_KEY))
    prim = pp.get("primary") if isinstance(pp.get("primary"), dict) else {}
    related = [r for r in pp.get("related") or [] if isinstance(r, dict) and r.get("policy_no")]
    primary = str(prim.get("policy_no") or _gc(raw.get("policy_no")).split("\n")[0]).strip()
    refs = list(pp.get("claim_references") or [])
    api = src in ("website_api", "api")
    if rawv and not api and not any(_ppm._norm_no(r.get("claim_no")) == _ppm._norm_no(rawv)
                                    for r in refs):
        refs.append({"claim_no": rawv, "policy_no": "", "documents": ["extracted claim field"]})
    api_pol = (_gc(raw.get("policy_no")).split("\n")[0].strip()
               if str((prov.get("policy_no") or {}).get("source") or "") in ("website_api", "api")
               else "")
    res = _ppm.claim_resolution(refs, primary, rawv if api else "", api_pol, 1 + len(related),
                                api_first=bool(api_c))
    return res["claim_no"], res


def _fire_hdr(hdr: dict, key: str) -> str:
    """A Report Builder header value -- or "" when it is a placeholder ("Awaited",
    "NA", blank): a display fallback the Builder echoed back is never a value, and
    must not stand in front of the sourced one."""
    v = _gc((hdr or {}).get(key)).strip()
    return "" if _FIRE_HDR_BLANK_RE.match(v) else v


# ── Fire ILA: API display precedence ─────────────────────────────────────────
# A present case-record (website API) value stays in its designated display field;
# a document that states it differently is kept and named (a surveyor note / conflict),
# never printed in its place. Display precedence is not contractual evidence: the
# policy analysis keeps reading the contract's own wording and periods. The only way
# another value prints is an EXPLICIT, attributed override record bound to the API
# value it replaces -- a value typed into the field or a header echo never is one.
_API_SRC = ("website_api", "api")
FIRE_API_DISPLAY_KEYS = {
    "insurer_claim_no": "Insurers' Claim No.", "policy_no": "Policy No.",
    "policy_period": "Period of Insurance", "type_of_policy": "Policy Type",
    "date_of_loss": "Date of Loss", "date_of_intimation": "Date of Intimation",
    "date_of_survey": "Date of Survey", "location_of_loss": "Place of Loss",
    "cause_of_loss_brief": "Cause of Loss", "md_intimated_loss": "Estimated loss (as intimated)",
    "insured_claim_no": "Insured's Claim No."}
API_OVERRIDES_KEY = "_api_display_overrides"
API_DISPLAY_TAG = "API_DISPLAY_KEPT"


def api_value(raw: Dict[str, Any], prov: Optional[Dict[str, Any]], key: str) -> str:
    """The case record's (website API) value of `key` as this field set carries it: the
    field itself while its provenance is the API, else the value a later writer displaced
    (a document writer's `replaced_value`, a Builder edit's `original_value`). '' when
    the API supplied nothing (a blank / 'Awaited' API value is no value)."""
    p, v = (prov or {}).get(key) or {}, (raw or {}).get(key)
    for _ in range(8):
        if not isinstance(p, dict):
            break
        s = str(p.get("source") or "")
        if s in _API_SRC:
            v = _gc(v).strip()
            return "" if not v or _FIRE_HDR_BLANK_RE.match(v) else v
        if s == "authorized_override":
            return _gc(p.get("api_value")).strip()
        if str(p.get("replaced_source") or "") in _API_SRC:
            v = _gc(p.get("replaced_value")).strip()
            return "" if not v or _FIRE_HDR_BLANK_RE.match(v) else v
        if "original_provenance" in p:
            v, p = p.get("original_value"), p.get("original_provenance")
            continue
        break
    return ""


def api_override(raw: Dict[str, Any], key: str, api: str) -> Dict[str, Any]:
    """The explicit, attributed override of the displayed case-record value of `key`
    ({} when none): a record in `_api_display_overrides` with the value, the basis, who
    and when, made against THIS API value (a changed API value withdraws it)."""
    try:
        recs = json.loads((raw or {}).get(API_OVERRIDES_KEY) or "{}")
    except (TypeError, ValueError):
        return {}
    r = recs.get(key) if isinstance(recs, dict) else None
    if not (isinstance(r, dict) and all(str(r.get(x) or "").strip() for x in ("value", "basis", "by", "at"))):
        return {}
    def _norm(x):                       # the API value as recorded vs as formatted here
        return _apply_fmt({key: _gc(x)}).get(key, x)
    return r if not builder_value_changed(_norm(r.get("api_value")), _norm(api)) else {}


def _fire_api_text(raw: Dict[str, Any], prov: Dict[str, Any], key: str) -> str:
    """The value the Fire ILA displays for an API-managed key when the case record holds
    one: the authorized override, else the case record's. '' when the API is blank."""
    api = api_value(raw, prov, key)
    if not api:
        return ""
    ov = api_override(raw, key, api)
    return _gc(ov.get("value")).strip() if ov else api


def _replace_notes(text: Any, prefixes: Tuple[str, ...], notes: List[str]) -> str:
    """`text` ('; '-joined notes) with every note starting with one of `prefixes`
    replaced by `notes` (a writer that owns tagged notes replaces its own)."""
    keep = [n.strip() for n in str(text or "").split(";")
            if n.strip() and not n.strip().startswith(prefixes)]
    return "; ".join(keep + [n for n in notes if n not in keep])


_FIRE_API_CONFLICT_TAGS = ("FACT_CONFLICT: place of loss (case record / claim documents)",
                           "CLAIM_NO_CONFLICT")


def fire_api_conflicts(fields: Dict[str, Any], prov: Dict[str, Any]) -> List[str]:
    """The material conflicts the Fire ILA's API display precedence leaves open (one
    '; '-free note each, CRITICAL for a FINAL issue): a claim number a document pairs with
    this policy beside the displayed case record's, and the place of loss a claim document
    records (fire_loss_location, repo_fill) beside the case record's. Pure."""
    out: List[str] = []
    try:
        res = report_claim_no(fields, prov, {}, api_first=True)[1]
        if res.get("status") == "api_displayed":
            out.append(str(res.get("basis") or "").replace(";", ","))
    except Exception as e:
        log.debug("claim display check skipped: %s", e)
    api_place = api_value(fields, prov, "location_of_loss")
    doc_place = _gc(fields.get("fire_loss_location")).strip()
    src = str(((prov or {}).get("fire_loss_location") or {}).get("source") or "")
    if api_place and doc_place and src.startswith("repo:"):
        from backend.rag.loc_match import location_match
        if not location_match(api_place, doc_place)[0]:
            out.append("%s: '%s' (website API, displayed) / '%s' (%s) - requires confirmation" % (
                _FIRE_API_CONFLICT_TAGS[0], api_place.replace(";", ","),
                doc_place.replace(";", ","), src[5:]))
    return out


_FIRE_API_ROWS = {"date_of_loss": "DATE OF LOSS", "date_of_intimation": "DATE OF INTIMATION TO US",
                  "date_of_survey": "DATE OF SURVEY", "location_of_loss": "PLACE OF LOSS",
                  "cause_of_loss_brief": "CAUSE OF LOSS"}


def _fire_api_display_findings(sections: List[Dict[str, Any]], page1: Dict[str, Any],
                               raw: Dict[str, Any], prov: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The case record's display values reached the report AS COMPOSED (API display
    precedence, Fire ILA): every designated row prints the case record's value or its
    authorised override -- one CRITICAL consistency finding per row that does not. A
    regression guard: compose_fire_ila applies the precedence itself. Pure."""
    from backend.rag import fire_evidence as _FE
    from backend.rag.narrative_guard import dates_in
    rows = {}
    for s in sections or []:
        if isinstance(s, dict) and s.get("key") == "claim_details":
            rows = {str(r.get("label") or ""): _gc(r.get("value")) for r in s.get("rows") or [] if isinstance(r, dict)}
    words = lambda t: set(re.findall(r"[a-z0-9]{2,}", str(t or "").lower()))
    alnum = lambda t: re.sub(r"[^a-z0-9]+", "", str(t or "").lower())
    checks = [(k, label, rows.get(label)) for k, label in _FIRE_API_ROWS.items()]
    checks += [("insurer_claim_no", "Insurers' Claim No.", str((page1 or {}).get("claim_no") or "")),
               ("policy_no", "Policy No.", " ".join(str(b[1]) for b in (page1 or {}).get("box") or []
                                                   if isinstance(b, (list, tuple)) and len(b) > 1))]
    out = []
    for k, label, got in checks:
        want = _fire_api_text(raw, prov, k)
        if not want or got is None or not str(got).strip() or got in (FIRE_USER_FILL, "Awaited"):
            continue
        if k.startswith("date_"):
            ok = set(dates_in(_fire_dates(want))) <= set(dates_in(got)) if dates_in(_fire_dates(want)) else True
        elif k in ("insurer_claim_no", "policy_no"):
            ok = alnum(want) in alnum(got)
        else:
            ok = words(want.split("\n")[0]) <= words(got)
        if not ok:
            out.append({"check": 13, "code": "API_DISPLAY_CHANGED", "section": "claim details",
                        "detail": "%s prints '%s'; the case record's value is '%s'" % (
                            label, _gc(got)[:120], want[:120]),
                        "severity": _FE.severity("API_DISPLAY_CHANGED"), "category": "Case record display value",
                        "action": _FE._RULES["API_DISPLAY_CHANGED"][2], "text": "",
                        "values": ["%s (printed)" % _gc(got)[:120], "%s (case record)" % want[:120]],
                        "evidence": [{"document": "", "label": "case record", "page": None}]})
    return out


def _fire_claim_status_findings(raw: Dict[str, Any], prov: Dict[str, Any], sections: List[Dict[str, Any]],
                                estimate: bool, bill_shown: bool, status_edited: bool) -> List[Dict[str, Any]]:
    """Release-review findings the fixed Claim Details / STATUS wording needs (Fire ILA):
    LOSS CLAIMED standing on a formal claim because the case record holds no estimated
    loss, and the standard LOR sentence ('... yet to be submitted') beside a record of
    documents already collected or recorded as not available. Named, never rewritten. Pure."""
    from backend.rag import fire_evidence as _FE
    from backend.rag.repo_fill import document_status
    text = {s.get("key"): " ".join(str(p) for p in s.get("paras") or []) for s in sections or []
            if isinstance(s, dict)}

    def finding(code, section, detail, sentence, values):
        return {"check": 15, "code": code, "section": section, "detail": detail,
                "severity": _FE.severity(code), "category": _FE._RULES[code][1],
                "action": _FE._RULES[code][2], "text": sentence, "values": values,
                "evidence": [{"document": "", "label": "case record", "page": None}]}
    out = []
    if bill_shown and not estimate:
        bill = _gc(raw.get("claim_bill_amount")).strip()
        out.append(finding("LOSS_CLAIMED_REVIEW", "claim details",
                           "the case record holds no estimated loss; LOSS CLAIMED shows the formal claim "
                           "on record (%s)" % bill, "", ["%s (formal claim)" % bill]))
    st = document_status(raw, prov)
    if not status_edited and (st["received"] or st["not_provided"]):
        vals = (["%s (recorded as collected)" % d for d in st["received"]]
                + ["%s (recorded as not available)" % d for d, _s in st["not_provided"]])
        out.append(finding("STATUS_TEMPLATE_REVIEW", "status",
                           "the standard STATUS line says the documents are yet to be submitted, while the "
                           "case records %s" % ", ".join(vals).replace(";", ","),
                           text.get("status", ""), vals))
    return out


def fire_api_display(fields: Dict[str, Any], prov: Dict[str, Any]) -> List[str]:
    """Fire ILA only (mutates): every API-managed key (FIRE_API_DISPLAY_KEYS) holds the
    case record's value -- or its authorized override. A value a document writer, a cached
    field or a Builder edit put in its place is kept in provenance (`displaced_value`),
    never printed; a Builder value that differs is named to the surveyor
    (API_DISPLAY_KEPT, surveyor-only) and the open conflicts are written
    (fire_api_conflicts). A blank API value locks nothing. Returns the keys whose value
    changed. Idempotent."""
    from backend.rag.policy_particulars import api_placeholder
    changed, notes = [], []
    for k, label in FIRE_API_DISPLAY_KEYS.items():
        api = api_value(fields, prov, k)
        if not api or (k == "type_of_policy" and api_placeholder(api)):
            continue
        p = dict(prov.get(k) or {})
        cur = _gc(fields.get(k)).strip()
        ov = api_override(fields, k, api)
        if ov:
            if cur != _gc(ov["value"]).strip() or p.get("source") != "authorized_override":
                fields[k] = _gc(ov["value"]).strip()
                prov[k] = {"source": "authorized_override", "api_value": api,
                           **{x: str(ov.get(x) or "") for x in ("basis", "by", "at")}}
                changed.append(k)
            continue
        if str(p.get("source") or "") not in _API_SRC:
            fields[k] = api
            p = prov[k] = {"source": "website_api", "rule": "API display precedence (Fire ILA)",
                           "displaced_value": cur, "displaced_provenance": p}
            changed.append(k)
        # a value the surveyor entered that the display kept out (re-stated on every run)
        typed = _gc(p.get("displaced_value")).strip()
        if typed and builder_value_changed(typed, api) and str(
                (p.get("displaced_provenance") or {}).get("source") or "") in ("manual", "user", "user_saved"):
            notes.append("%s: %s - the value entered '%s' differs from the case record's '%s', "
                         "which is displayed - an explicit attributed override is required to "
                         "print another value" % (API_DISPLAY_TAG, label, typed.replace(";", ","),
                                                  api.replace(";", ",")))
    cov = _replace_notes(fields.get("_coverage_notes"), (API_DISPLAY_TAG,), notes)
    if cov != str(fields.get("_coverage_notes") or ""):
        fields["_coverage_notes"] = cov
    fc = _replace_notes(fields.get("_fact_conflicts"), _FIRE_API_CONFLICT_TAGS,
                        fire_api_conflicts(fields, prov))
    # an older note naming the schedule's period as printed no longer describes the report
    fc = fc.replace("the policy schedule's period is printed",
                    "the case record's period is displayed, the policy schedule's period "
                    "requires confirmation") if str((prov.get("policy_period") or {}).get(
                        "source") or "") in _API_SRC else fc
    if fc != str(fields.get("_fact_conflicts") or ""):
        fields["_fact_conflicts"] = fc
    return changed


def _fire_drop_title(paras: List[str], *titles: str) -> List[str]:
    """A model section that repeats its own heading at its start ("# CAUSE OF
    LOSS The insured ...") prints the heading twice; the leading copy is dropped
    (report_text.strip_section_heading -- the one section-body sanitizer)."""
    if not paras:
        return paras
    head = strip_section_heading(paras[0], titles)
    return ([head] if head.strip() else []) + list(paras[1:])


def _fire_deshout(v: str) -> str:
    v = (v or "").strip()
    return (v[:1].upper() + v[1:].lower()) if v.isupper() else v


def _fire_duration(t) -> str:
    """Part of the day of a recorded time of loss: '5:00 AM' -> 'morning'.
    From the stated hour when there is one, else from a stated part of day."""
    s = str(t or "").lower()
    m = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?\s*m\.?|p\.?\s*m\.?|hrs?|hours)?\b", s)
    if m:
        h = int(m.group(1))
        ap = (m.group(3) or "").replace(".", "").replace(" ", "")
        if ap.startswith("p") and h < 12:
            h += 12
        elif ap.startswith("a") and h == 12:
            h = 0
        if 0 <= h <= 23 and (ap or m.group(2)):
            return ("early hours" if h < 4 else "morning" if h < 12 else
                    "afternoon" if h < 16 else "evening" if h < 20 else "night")
    for w in ("early hours", "early morning", "morning", "afternoon", "evening",
              "midnight", "night"):
        if w in s:
            return "night" if w == "midnight" else w
    return ""


def _fire_paras(v, typed: bool = False) -> List[str]:
    """Paragraphs of a Fire prose value: source visual wraps joined first (a
    wrap is not a paragraph), shouting sentences in sentence case -- except the
    surveyor's own text (`typed`), which prints as typed."""
    return [p.strip() for p in re.split(r"\n\s*\n|\n", (_gc(v) if typed else _style_value(
        "fire_circumstances", _gc(v))) or "") if p.strip()]


def _fire_label(v) -> str:
    """A policy row label (Sum Insured item, excess type): ONE logical phrase --
    no source line break, tab or glued comma -- in Smart Title Case per item."""
    return smart_title(collapse_source_soft_wraps(_gc(v), phrase=True).rstrip(" ,;"),
                       segments=True)


def _fire_statement_paras(v) -> List[str]:
    """The quoted statement's paragraphs: its OWN words, cleaned of OCR
    whitespace and visual wraps only (no casing, money, date or list rewrite)."""
    s = collapse_source_soft_wraps(str(v or "").replace("\r", ""))
    # A line break the collapse kept (after a sentence, before a 'Label:' line)
    # is the statement's own line: its own paragraph, never a manual break
    # inside a justified paragraph (Word stretches that line).
    return [p.strip() for p in re.split(r"\n", s or "") if p.strip()]


def _statement_blocks(sec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The statement section's blocks (one per maker); a model saved before blocks
    existed is one block of its intro + quote, printed as it was saved."""
    blocks = [b for b in (sec or {}).get("blocks") or [] if isinstance(b, dict)]
    if blocks:
        return blocks
    intro = (sec or {}).get("intro")
    return [{"intro": [intro] if isinstance(intro, str) else list(intro or []), "note": [],
             "quote": list((sec or {}).get("quote") or [])}]


def _statement_presentation(sec: Dict[str, Any]) -> List[Dict[str, str]]:
    """Shared Word/PDF presentation; records, edits and review gates stay separate.

    Labels are editorial paragraphs, never part of a source statement. All review
    notices precede the single quotation, including notices for later speakers.
    """
    blocks = _statement_blocks(sec)
    if any(b.get("representation") for b in blocks):
        # Classified Fire ILA statements distinguish originals from translations.
        # Existing profiles/legacy blocks retain their registered presentation.
        out = []
        for block in blocks:
            if len(blocks)>1:
                out.append({"kind": "speaker", "text": block.get("label") or block.get("title") or "Statement:"})
            out.extend({"kind": "intro", "text": t} for t in block.get("intro") or [])
            out.extend({"kind": "note", "text": t} for t in block.get("note") or [])
            if block.get("quote_markers"):
                out.append({"kind": "marker", "text": "Quote"})
            out.extend({"kind": "testimony", "text": t} for t in block.get("quote") or [])
            if block.get("quote_markers"):
                out.append({"kind": "marker", "text": "Unquote"})
        return out
    quoted = [b for b in blocks if b.get("quote")]
    multiple = len(quoted) > 1
    intro, notices = [], []
    for b in blocks:
        for line in b.get("intro") or []:
            if str(line).strip():
                line = str(line).strip()
                if multiple and b.get("intro_edited") is False:
                    from backend.rag.statement_fidelity import _QUOTED_AS_UNDER
                    line = line.removesuffix(", " + _QUOTED_AS_UNDER).rstrip(".,") + "."
                intro.append(line)
        for line in b.get("note") or []:
            if str(line).strip():
                prefix = (str(b.get("label") or "Statement") + " ") if multiple else ""
                notices.append({"kind": "note", "text": prefix + str(line)})
    if multiple and intro:
        intro.append("The statements are reproduced below:")
    out = ([{"kind": "intro", "text": " ".join(intro)}] if intro else []) + notices
    if quoted:
        out.append({"kind": "marker", "text": "Quote"})
        for index, b in enumerate(quoted, 1):
            if multiple:
                out.append({"kind": "speaker", "text": b.get("label") or "Statement %d:" % index})
            out.extend({"kind": "testimony", "text": q} for q in b["quote"])
        out.append({"kind": "marker", "text": "Unquote"})
    return out


def _fire_shop(business: str) -> str:
    """TYPE OF SHOP from the insured's business as the evidence states it:
    'textile dyeing business' -> 'Textile Dyeing'. At most three words; "" when none."""
    w = re.sub(r"\b(?:business(?:es)?|activit(?:y|ies)|industr(?:y|ies)|trade|unit|"
               r"company|firm|works?)\b", " ", str(business or ""), flags=re.I)
    w = re.sub(r"^\s*(?:the|a|an)\s+", "", re.sub(r"[^\w&\s-]", " ", w), flags=re.I)
    return " ".join(x[:1].upper() + x[1:] for x in w.split()[:3])


# "... is a limited company engaged in steel casting activities in <city>" ->
# "steel casting activities". The About the Insured paragraph is evidence-driven
# (§5.9), so the business it states is evidence; it is read only when the
# structured business phrase came back empty.
_ENGAGED_IN_RE = re.compile(
    r"\bengaged\s+in\s+(?:the\s+)?(?:business\s+of\s+|manufactur(?:e|ing)\s+of\s+)?"
    r"([A-Za-z][A-Za-z&\s-]{2,60}?)(?=\s+(?:at|in|from|since|with|having|for)\b|[.,;(]|$)",
    re.I)


def _fire_business(sem, raw) -> str:
    """The insured's business as the evidence states it: the structured
    fire_semantic phrase, else what About the Insured says the insured is
    engaged in. "" when neither states one -- never guessed."""
    biz = re.sub(r"^the\s+", "", str((sem or {}).get("insured_business_short") or "").strip(),
                 flags=re.I)
    if biz:
        return biz
    m = _ENGAGED_IN_RE.search(re.sub(r"<[^>]+>", " ", _gc(raw.get("about_the_insured"))))
    return m.group(1).strip() if m else ""


def _fire_addr(v) -> str:
    """One-line address as printed, without stray OCR punctuation (', .')."""
    s = clean_address(_smart_caps(_gc(v))).replace("\n", ", ")
    s = re.sub(r"\s*,[\s,.]*", ", ", s)          # ' ,' / ',,' / ', .' -> ', '
    return re.sub(r"\s{2,}", " ", s).strip().rstrip(".,")


# Client-facing name of a document, from its CLASSIFIED type -- never from its
# uploaded file name ("DocScanner 17 Sept 2026 4-10_pm", a misspelt mail
# subject). The file name stays in the internal provenance (_policy_identity,
# _fact_conflicts); the report states the fact and the kind of document.
_CLIENT_DOC_LABELS = CLIENT_DOC_LABELS


def _client_doc_refers(doc_type) -> str:
    """'The claim intimation refers' / 'The documents on record refer'."""
    lbl = _CLIENT_DOC_LABELS.get(str(doc_type or "").strip().upper())
    return f"The {lbl} refers" if lbl else "The documents on record refer"


def _event_dispute_line(raw: dict) -> str:
    """The deterministic Observations point for an event the documents DATE
    differently (evidence_reconcile): every date with the kind of document that
    states it, none chosen -- no reading is ever settled by digital text or a count."""
    try:
        ev = json.loads(raw.get("_event_readings") or "{}")
    except (TypeError, ValueError):
        return ""
    names = {"DESTUFF": "destuffing", "ARRIVAL": "arrival", "SEAL_CUT": "seal cut",
             "DELIVERY": "delivery"}
    parts = []
    for e, c in sorted((ev or {}).items()) if isinstance(ev, dict) else []:
        if not isinstance(c, dict):
            continue
        vals = ["%s (%s)" % (r.get("date"), ", ".join(r.get("labels") or ["documents on record"]))
                for r in c.get("readings") or [] if isinstance(r, dict)]
        if len(vals) > 1:
            parts.append("%s: %s" % (names.get(e, str(e).lower()), " / ".join(vals)))
    if not parts:
        return ""
    return ("The documents record differing dates - " + "; ".join(parts)
            + ". The correct date is subject to verification.")


def _fire_conflict_line(conflicts) -> str:
    """The deterministic Observations point for ratings the documents state
    differently: every value with the document it came from, none chosen."""
    parts = []
    for c in conflicts or []:
        by_doc: Dict[str, List[str]] = {}
        for r in c.get("readings") or []:
            for d in r.get("docs") or []:
                by_doc.setdefault(d, []).append(f"{r.get('value')} {c.get('unit')}")
        # the document by what its content is (the conflict's own labels), never its file name
        _lbl = c.get("labels") if isinstance(c.get("labels"), dict) else {}
        vals, _used = [], set()
        for d, v in by_doc.items():
            name = _lbl.get(d) if _lbl.get(d) not in (None, "", "documents on record") else "a claim document"
            if name in _used:                      # two documents of one kind stay two
                name = "another " + re.sub(r"^(?:a|an|the)\s+", "", name)
            _used.add(name)
            vals.append(" / ".join(v) + f" ({name}"
                        + (", differing readings within the same document)" if len(v) > 1 else ")"))
        if vals:
            parts.append(f"{c.get('unit')}: " + ", ".join(vals))
    if not parts:
        return ""
    return ("The documents record differing ratings for the affected item - "
            + "; ".join(parts) + ". The correct value is subject to verification.")


_AFFECTED_NAMES_MAX = 6      # ponytail: names in a sentence; more points to the table


def _fire_supported_attendances(raw: dict) -> list:
    """Document-linked attendances from the existing server-owned visit ledger.

    The ledger already excludes proposed/remote visits, unrelated event dates
    and uncorroborated unreliable readings. An API-only date has no records and
    cannot independently establish attendance here.
    """
    return [v for v in _visits_of(raw) if v.get("records") and v.get("dates")]


_OUR_SURVEY_TYPES = ("JIR", "MOM", "SURVEY")
_PREMISES_GENERIC = frozenset(("the", "and", "of", "at", "in", "unit", "area", "section", "department",
                               "dept", "including", "industrial", "road", "near", "ltd", "limited", "pvt",
                               "private", "india", "pin", "code", "plot", "sector", "floor", "ground"))


def _fire_same_premises(place: str, reading: str) -> bool:
    """An incident reading that names an AREA INSIDE the recorded premises ('packing area of
    the dye house, B.T.M., Banswara' within 'Unit - BTM Including Dye House, ..., Banswara')
    is the same place, not another location: >= 3 distinctive words shared and no number
    the place does not carry (a different plot / unit number is always another place)."""
    def toks(s):
        return {t for t in re.findall(r"[a-z0-9]+", re.sub(r"(?<=\b[a-z])\.(?=[a-z]\b)", "",
                                                             str(s).lower()))
                if (len(t) >= 3 or t.isdigit()) and t not in _PREMISES_GENERIC}
    a, b = toks(place), toks(reading)
    if {t for t in b if any(c.isdigit() for c in t)} - a:
        return False
    return len(a & b) >= 3


def _fire_doc_types(raw: dict) -> dict:
    """{document: classified type} from the enrich pass's document inventory."""
    inv = _fire_json(raw, "_fire_ila_document_inventory") or []
    return {str(d.get("document")): str(d.get("doc_type") or "").upper()
            for d in inv if isinstance(d, dict)}


def _fire_later_survey_readings(raw: dict) -> list:
    """Release items for a later survey date that only OUR record states and the visit
    ledger did not establish (e.g. an unreliable transcription with no second source):
    never an AKG visit by itself, never a discrepancy of the first survey date."""
    facts = _fire_json(raw, "_event_facts") or []
    recorded = set(_fire_date_list(raw.get("date_of_survey")))
    known = {tuple(d) for v in _visits_of(raw) for d in v.get("dates") or []}
    types, out = _fire_doc_types(raw), []
    for fact in facts if isinstance(facts, list) else []:
        if not (isinstance(fact, dict) and fact.get("field") == "date_of_survey"
                and fact.get("event_type") == "SURVEY" and fact.get("status") == "RECORDED_IN_DOCUMENT"):
            continue
        dates = set(_fire_date_list(fact.get("value")))
        if (recorded and dates and types.get(str(fact.get("source") or "")) in _OUR_SURVEY_TYPES
                and all(d > min(recorded) for d in dates)
                and not {(d.year, d.month, d.day) for d in dates} <= known):
            out.append({"code": "SURVEY_VISIT_UNVERIFIED", "section": "observations", "severity": "major",
                        "category": "Fire ILA section contract",
                        "detail": "A later survey date (%s) is recorded in a survey record, but the attendance "
                                  "is not established by a second source; it is not printed as an AKG visit."
                                  % _fire_dates(fact.get("value")),
                        "text": "", "values": [str(fact.get("value") or "")],
                        "evidence": [{"document": fact.get("source"), "page": fact.get("pages")}],
                        "action": "Confirm the attendance; once established it is reported visit-wise."})
    return out


def _fire_chronology_discrepancies(raw: dict, prov: dict) -> dict:
    """Compare like events in retained evidence; never choose or overwrite dates.

    A statement's issue date is not a survey; API intimation/appointment aliases
    are not evidence of attendance. Explicit surveyor date corrections stand.
    """
    facts = _fire_json(raw, "_event_facts") or []
    out = {}
    for key, event, label in (("date_of_loss", "INCIDENT", "loss date"),
                              ("date_of_survey", "SURVEY", "survey date")):
        if str((prov.get(key) or {}).get("source") or "") not in ("api", "website_api"):
            continue
        recorded = set(_fire_date_list(raw.get(key)))
        readings = []
        for fact in facts if isinstance(facts, list) else []:
            if not isinstance(fact, dict) or fact.get("field") != key or fact.get("event_type") != event:
                continue
            if fact.get("status") != "RECORDED_IN_DOCUMENT":
                continue
            dates = set(_fire_date_list(fact.get("value")))
            if recorded and dates and dates != recorded and key == "date_of_survey":
                # OUR survey date is read only from OUR survey records: another party's
                # inspection (an earlier firm's report) is a different event, and a LATER
                # date in our own record is a possible later attendance (named to the
                # surveyor by _fire_later_survey_readings) -- neither re-reads our survey.
                # (survey_record_role: only a POSITIVE other-party role is skipped; a document
                # whose type is unknown / GENERAL is still compared, as it always was)
                from backend.rag.repo_fill import survey_record_role as _srr
                _role = _srr(_fire_doc_types(raw).get(str(fact.get("source") or ""), ""),
                             roles=fact.get("source_roles") or ())
                if _role == "other" or (_role == "ours" and all(d > min(recorded) for d in dates)):
                    continue
            if recorded and dates and dates != recorded:
                if (key == "date_of_survey" and all(d > min(recorded) for d in dates)
                        and any({tuple(d) for d in v["dates"]} &
                                {(d.year, d.month, d.day) for d in recorded}
                                for v in _fire_supported_attendances(raw))):
                    # A separately established later attendance is not a second
                    # reading of the initial API survey. Match BOTH the source
                    # record and its date; an unrelated/unverified date, or a
                    # conflicting reading of the initial record, stays reviewable.
                    if any(fact.get("source") in v.get("records", []) and
                           {(d.year, d.month, d.day) for d in dates} <=
                           {tuple(d) for d in v["dates"]}
                           for v in _fire_supported_attendances(raw)):
                        continue
                readings.append("%s (%s)" % (_fire_dates(fact["value"]),
                                             fact.get("source") or "claim document"))
        if readings:
            out[key] = ("The case record gives the %s as %s; the documentary date readings include %s. "
                        "The recorded value is retained and the discrepancy requires surveyor review."
                        % (label, _fire_dates(raw.get(key)), "; ".join(dict.fromkeys(readings))))
            visit_note = str(raw.get("reason_of_delay") or "").strip()
            visit_source = str((prov.get("reason_of_delay") or {}).get("source") or "")
            if (key == "date_of_survey" and visit_source.startswith("repo:")
                    and re.search(r"\bvisit(?:ed)?\b", visit_note, re.I)
                    and _fire_date_list(visit_note)):
                out[key] += ' The source also reports: “%s” (%s).' % (visit_note, visit_source[5:])
    return out


def compose_fire_ila(report: dict) -> dict:
    """The complete Fire ILA model + provenance. Pure; zero AI."""
    from backend.rag.repo_fill import fire_si_counted, fire_si_total
    from backend.rag.loc_match import location_match
    raw = dict((report or {}).get("raw_fields") or {})
    prov = {k: (dict(v) if isinstance(v, dict) else v)
            for k, v in ((report or {}).get("field_provenance") or {}).items()}
    # API display precedence, on this composition's own copies: a saved report or a
    # field set composed outside generation prints exactly what generation would
    _api_changed = fire_api_display(raw, prov)
    if _api_changed:
        raw.update(_apply_fmt({k: raw[k] for k in _api_changed if k in raw}))
    from backend.rag.fire_ila_fields import recover as _recover_ila_fields
    raw, prov, _field_recovery = _recover_ila_fields(raw, prov)
    from backend.rag import fire_ila_intelligence as _FII
    raw, prov = _FII.enrich(raw, prov)
    hdr = (report or {}).get("header_overrides") or raw.get("_header_overrides") or {}
    if isinstance(hdr, str):              # the Builder's copy travels as JSON text
        try:
            hdr = json.loads(hdr) or {}
        except ValueError:
            hdr = {}
    hdr = hdr if isinstance(hdr, dict) else {}
    P: List[Dict[str, str]] = []

    def rec(field, value, key="", source="", doc="", kind="", evidence=""):
        if key and not source:
            source, doc, kind, evidence = _fire_source(prov, key)
        if value in ("", None, FIRE_USER_FILL, FIRE_NOT_FOUND) and not source:
            source, kind = "missing", "user_fill" if value != FIRE_NOT_FOUND else "not_found"
        P.append({"field": field, "value": value, "source": source,
                  "source_document": doc, "deterministic_or_llm": kind,
                  "evidence_reference": evidence})
        return value

    sem = _fire_json(raw, "fire_semantic") or {}
    sem = sem if isinstance(sem, dict) else {}
    pm = sem.get("property_match") if isinstance(sem.get("property_match"), dict) else {}
    sem_src = _fire_source(prov, "fire_semantic")
    seed = _fire_json(raw, "_fire_seed")
    seed = seed if isinstance(seed, dict) else {}
    V: Dict[str, str] = {}          # editor key -> the value this report prints
    V.update({k: raw[k] for k in ("policy_excess", "fire_time_of_loss", "fire_construction") if raw.get(k)})
    V.update({r["field"]: raw[r["field"]] for r in _field_recovery
              if r["state"] == "recovered_documentary"})

    def _typed(key):
        """True when `key` holds the surveyor's own text (a Builder edit): it
        prints as typed, never re-cased."""
        return str((prov.get(key) or {}).get("source") or "") in ("manual", "user", "user_saved")

    def _cleared(key):
        return key in raw and _typed(key) and not str(raw.get(key) or "").strip()

    def edited(key):
        """The surveyor's own text for a derived key ("" when the value is the
        one the Builder was handed, i.e. untouched). A JSON payload (the table)
        is read cell by cell, never through the backstop as one line."""
        v = (_gc_payload if key in _JSON_PAYLOAD_KEYS else _gc)(raw.get(key)).strip()
        return v if v and _fire_fp(v) != seed.get(key) else ""

    def paras_of(text):
        return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]

    def final(key, computed, label):
        """The printed paragraphs of a derived key: the surveyor's edit (its
        provenance record replacing the composed one), else the composed text."""
        if _cleared(key):
            V[key] = ""
            rec(label, "", source="USER", doc="Report Builder intentional blank", kind="user_edit")
            return [""]
        e = (_gc(raw.get(key)).strip() if key in _FIRE_KEY_PURVIEW and _typed(key) else edited(key))
        V[key] = e or computed
        if not e:
            return paras_of(computed) or [computed]
        for i in range(len(P) - 1, -1, -1):
            if P[i]["field"] == label:
                del P[i]
                break
        rec(label, e, source="USER", doc="Report Builder edit", kind="user_edit")
        return paras_of(e)

    def _first(*keys):
        for k in keys:
            if _gc(raw.get(k)).strip():
                return k
        return ""

    # ── Page 1 ───────────────────────────────────────────────────────────────
    ref = _gc(hdr.get("ref_no") or raw.get("ref_no") or raw.get("akg_ref")).strip()
    date = _gc(hdr.get("date") or (report or {}).get("generated_at")
               or datetime.now().strftime("%d-%m-%Y")).strip()
    from backend.rag.party_resolver import same_name as _same_nm, split_name as _split_nm
    _ins_h = _fire_hdr(hdr, "insurer")
    _ins_r = str(raw.get("insurer") or "")
    if (_ins_h and "\n" not in str(_ins_h).strip() and "\n" in _ins_r.strip()
            and _same_nm(_split_nm(str(_ins_h)), _split_nm(_ins_r))):
        _ins_h = ""
    ins_v = _addr_only(_strip_ms(_party_caps(_gc(canonical_party(_ins_h or raw.get("insurer"))))))
    ins_lines = [ln.strip() for ln in ins_v.split("\n") if ln.strip()]
    ins_lines = ins_lines[:1] + [w for ln in ins_lines[1:] for w in _wrap_address_lines(ln)]
    # The insurer's office the report is addressed to (party_resolver: the case record's,
    # else the appointing correspondence's, else the office handling this policy). None
    # established -> the red slot under the name: the surveyor confirms the office.
    if not ins_lines:
        ins_lines = [FIRE_USER_FILL]
    elif len(ins_lines) == 1:
        ins_lines.append(FIRE_USER_FILL)
    # "Awaited" is the DISPLAY fallback when no claim number is sourced -- never a
    # value that stands in front of one (a Builder header echoing it back included).
    # The claim number for THIS policy, by relationship (report_claim_no); a conflict
    # prints the red user slot until the surveyor selects one. The case record's own
    # number is displayed whenever it has one (API display precedence).
    claim_no, _cres = report_claim_no(raw, prov, hdr, api_first=True)
    claim_no = claim_no or (FIRE_USER_FILL if _cres.get("status") == "conflict" else "Awaited")
    from backend.rag import policy_particulars as _ppm
    pp = _ppm.loads(raw.get(_ppm.PARTICULARS_KEY))
    prim = pp.get("primary") if isinstance(pp.get("primary"), dict) else {}
    related = [r for r in pp.get("related") or [] if isinstance(r, dict) and r.get("policy_no")]
    insd = _party_caps(_gc(canonical_party(raw.get("insured"))))
    insd_lines = [ln.strip() for ln in insd.split("\n") if ln.strip()]
    insd_lines = insd_lines[:1] + [w for ln in insd_lines[1:] for w in _wrap_address_lines(ln)]
    insured_name = insd_lines[0] if insd_lines else FIRE_USER_FILL
    # API display precedence: the case record's product and number are displayed; the
    # contract's different product is a surveyor-only POLICY_TYPE_CONFLICT and stays the
    # policy-content source (particulars, purview). No API value -> the contract's.
    ptype = _smart_caps(_gc(_ppm.report_policy_type(raw, pp, prov, api_first=True)),
                        True).strip().rstrip(".,")
    pno = (_fire_api_text(raw, prov, "policy_no")
           or _gc(hdr.get("policy_no") or raw.get("policy_no"))).split("\n")[0].strip()
    policy_tn = "\n".join(x for x in (ptype, pno) if x) or FIRE_USER_FILL
    if hdr.get("ref_no"):
        rec("Ref. No.", ref, source="USER", doc="header override", kind="user_edit")
    else:
        rec("Ref. No.", ref or FIRE_USER_FILL, _first("ref_no", "akg_ref"))
    rec("Date", date, source="DETERMINISTIC", doc="report date / header override",
        kind="deterministic")
    rec("Insurer", "\n".join(ins_lines) or FIRE_USER_FILL, "insurer")
    _ibasis = (prov.get("insurer_address") or {}).get("basis") if isinstance(prov.get("insurer_address"), dict) else None
    rec("Insurer address", "\n".join(ins_lines[1:]),
        source="USER" if _fire_hdr(hdr, "insurer") else "missing" if ins_lines[1:] == [FIRE_USER_FILL]
        else _fire_source(prov, "insurer")[0],
        doc=("header override" if _fire_hdr(hdr, "insurer") else
             json.dumps(_ibasis, ensure_ascii=False) if isinstance(_ibasis, dict) else str(_ibasis or "")),
        kind="user_edit" if _fire_hdr(hdr, "insurer") else "office_resolution")
    if _cres.get("status") == "conflict":
        rec("Insurers' Claim No.", claim_no, source="missing",
            doc="claim numbers compete for this policy - the surveyor selects one",
            kind="user_fill", evidence=str(_cres.get("basis") or ""))
    elif claim_no == "Awaited":
        rec("Insurers' Claim No.", claim_no, source="missing",
            doc="no claim number in the API or the claim documents", kind="display_fallback")
    elif _cres.get("status") in ("selected", "authorized_override"):
        rec("Insurers' Claim No.", claim_no, source="USER", doc=str(_cres.get("basis")),
            kind="user_edit")
    elif _cres.get("status") == "api_displayed":
        rec("Insurers' Claim No.", claim_no, "insurer_claim_no", evidence=str(_cres.get("basis") or ""))
    elif "case record" in str(_cres.get("basis")):
        rec("Insurers' Claim No.", claim_no, "insurer_claim_no")
    else:
        rec("Insurers' Claim No.", claim_no, source="CLAIM DOCUMENT",
            doc="claim correspondence (policy_particulars)", kind="deterministic",
            evidence=str(_cres.get("basis") or ""))
    rec("Name of the Insured", insured_name, "insured")
    rec("Policy Type & No.", policy_tn, "policy_no")
    # the OPTIONAL page-1 photograph: the one the surveyor chose (header 'page1_photo'),
    # only when it is one of this report's own photographs
    _p1_photo = str(hdr.get("page1_photo") or "").strip()
    _p1_photo = _p1_photo if _p1_photo in _valid_photos((report or {}).get("photo_paths")) else ""
    if _p1_photo:
        rec("Page-1 photograph", os.path.basename(_p1_photo), source="USER",
            doc="Report Builder photo selection", kind="user_selection")
    page1 = {"title": FIRE_ILA_TITLE, "subtitle": FIRE_ILA_SUBTITLE,
             "ref_no": ref or FIRE_USER_FILL, "date": date,
             "insurer_lines": ins_lines, "claim_no": claim_no,
             "box": [["NAME OF THE INSURED", insured_name],
                     ["POLICY TYPE & NO.", policy_tn]],
             "photo": _p1_photo}

    # ── Claim details ────────────────────────────────────────────────────────
    k_dol = _first("date_of_loss")
    # An intimation date is never filled from the appointment date (or the reverse):
    # each event keeps its own field and its own evidence.
    k_doi = _first("date_of_intimation", "intimation_date")
    k_dos = _first("date_of_survey")
    dol, doi = (_fire_date(raw.get(k)) if k else "" for k in (k_dol, k_doi))
    # A survey held on several days is printed with every day, never the first only.
    dos = _fire_dates(raw.get(k_dos)) if k_dos else ""
    chronology_discrepancies = _fire_chronology_discrepancies(raw, prov)
    # The APPOINTMENT as evidenced: the appointing mail's own date (the claim
    # documents, repo_fill.appointment_evidence), else the case record's date of
    # appointment -- never the intimation date, and 'vide email' only for a mail.
    _mails = [m for m in (_fire_json(raw, "_appointment_evidence") or []) if isinstance(m, dict)
              and m.get("date")]
    appoint_mail = _fire_date(_mails[0]["date"]) if _mails else ""
    k_doa = _first("date_of_appointment")
    # the case record's date_of_appointment is the legacy name of its INTIMATION date
    # (case_api): only a document's or the surveyor's value is an appointment date
    _doa_api = bool(k_doa) and str((prov.get(k_doa) or {}).get("source") or "") in ("website_api", "api")
    appoint_rec = _fire_date(raw.get(k_doa)) if k_doa and not _doa_api else ""
    # PLACE OF LOSS is where the loss occurred. repo_fill resolves it when the
    # recorded loss address is really where the survey was held; the survey /
    # repair location is kept apart and never printed as the place of loss.
    k_place = _first("fire_loss_location", "location_of_loss")
    place = _fire_addr(raw.get(k_place)) if k_place else ""
    survey_loc = _fire_addr(raw.get("fire_survey_location"))
    # Where the claim documents place the INCIDENT (repo_fill.incident_locations):
    # a reading that is not the recorded place of loss keeps the two apart in every
    # analysis that compares a location (never resolved here).
    inc_locs = [r for r in (_fire_json(raw, "_incident_locations") or [])
                if isinstance(r, dict) and str(r.get("value") or "").strip()]
    inc_other = [r for r in inc_locs if place and not location_match(place, str(r["value"]))[0]
                 and not _fire_same_premises(place, str(r["value"]))]
    # API display precedence: PLACE OF LOSS shows the case record's place of loss. A claim
    # document's different reading (fire_loss_location) stays the place every analysis
    # compares, and the two are stated apart -- never one printed in the other's row.
    _place_api = _fire_addr(_fire_api_text(raw, prov, "location_of_loss"))
    _place_disagree = bool(_place_api and place and not location_match(_place_api, place)[0])
    place_shown = _place_api or place
    loc_conflict = bool(inc_other) or _place_disagree
    # the peril the case record names vs the one the claim documents record
    # (repo_fill.fire_read_evidence): open until the surveyor reconciles it
    peril_conflict = "FACT_CONFLICT: cause of loss (peril)" in str(raw.get("_fact_conflicts") or "")
    k_cause = _first("cause_of_loss_brief", "cause_of_loss_short")
    cause_brief = _fire_deshout(_gc(raw.get(k_cause)).split("\n")[0]) if k_cause else ""
    from backend.rag.repo_fill import fire_strip_contested, verified_conflicts
    conflicts = [c for c in (_fire_json(raw, "fire_spec_conflicts") or []) if isinstance(c, dict)]
    # A rating the documents dispute is reported (Observations), never printed
    # here as the item's settled specification -- unless the surveyor typed the
    # item: that is a human reading of the document, printed as written, and a
    # rating it states settles that rating for the documents that carry it.
    from backend.rag import affected_items as _AI
    # The Builder edits AFFECTED ITEMS as a TABLE (affected_items_rows); an edited
    # table is the surveyor's reading of the items, printed as typed. An older
    # Builder text edit of fire_affected_items still counts.
    rows_edit = edited(_AI.ROWS_KEY)
    aff_rows = _AI.rows_from_json(rows_edit) if rows_edit else []
    aff_edit = _AI.rows_to_text(aff_rows) if rows_edit else edited("fire_affected_items")
    if aff_edit:
        conflicts = verified_conflicts(conflicts, aff_edit)
    from backend.rag.repo_fill import fire_affected_semantics
    # The rows AS EXTRACTED (repo_fill._fire_source_item_rows): each source entry with
    # its own identity -- never converted to text and parsed back (an 'E. Rikshaw'
    # line read as an ordered list item, a group heading glued to a quantity cell, two
    # entries of one name collapsed). The text path stays for a case with no
    # structured list (an API / typed value).
    _rows_intentionally_empty = bool(rows_edit) and not aff_rows
    src_rows = [] if aff_edit or _rows_intentionally_empty else [r for r in (_fire_json(raw, "fire_item_rows_source") or [])
                                    if isinstance(r, dict)]
    from backend.rag.fire_ila_fields import affected_source_rows as _select_ila_rows
    src_rows, _excluded_source_rows = _select_ila_rows(src_rows)
    aff_left_out: List[str] = []
    if aff_edit or _rows_intentionally_empty:
        affected = aff_edit
    elif src_rows or _excluded_source_rows:
        # a reading the source cannot support prints marked, never as an established term
        aff_rows = _AI.consolidate_book_rows(_AI.mark_unclear(_AI.rows_from_source(src_rows)), raw)
        # Source status was assigned in the Fire ILA evidence mapping. Keep it
        # visible in condition cells without changing the shared row renderer.
        _status_rows = {str(r.get("row_id") or ""): r for r in src_rows if r.get("row_id")}
        for _row in aff_rows:
            _source_row = _status_rows.get(str(_row.get("row_id") or "")) or {}
            if _source_row.get("damage_status"):
                _row["damage_status"] = _source_row["damage_status"]
        affected = _AI.rows_to_text(aff_rows)
        if conflicts:
            affected = fire_strip_contested(affected, conflicts)
            aff_rows = [dict(r, specification=fire_strip_contested(r.get("specification") or "", conflicts))
                        for r in aff_rows]
    else:
        # What was harmed or possibly harmed -- never what was merely present, and a
        # population with its subsets as one line (fire_affected_semantics).
        from backend.rag.repo_fill import loss_kind as _lk, PHYSICAL_DAMAGE as _PD
        affected, aff_left_out = fire_affected_semantics(fire_strip_contested(
            _debold(_compose_affected_items(raw)), conflicts), physical=_lk(raw) == _PD)
        affected = affected.strip()
    V["fire_affected_items"] = affected or FIRE_USER_FILL
    if not rows_edit and not src_rows and not _excluded_source_rows:
        aff_rows = _AI.rows_from_text(affected, lambda ln: bool(_SPEC_HDR_LINE_RE.match(ln)))
    V[_AI.ROWS_KEY] = _AI.dumps(aff_rows)
    V["_fire_ila_field_recovery"] = json.dumps(_field_recovery, ensure_ascii=False)
    V["_fire_ila_excluded_inventory"] = json.dumps(_excluded_source_rows, ensure_ascii=False)
    # every row checked before it renders: a visible review issue, never a silent drop
    for _iss in _AI.validate_rows(aff_rows):
        rec("Affected Items: review row %s" % _iss["row"], _iss["detail"], source="DETERMINISTIC",
            doc="affected_items.validate_rows", kind="review_issue", evidence=_iss["code"])
    V["_affected_items_issues"] = json.dumps(_AI.validate_rows(aff_rows), ensure_ascii=False)
    # The affected property's NAMES (no figures, no context), for sentences.
    _alines = [ln for ln in (affected or "").split("\n") if ln.strip()]
    _blines = [ln for ln in _alines if re.match(r"^\s*[•◦➤*]", ln)] or _alines  # items, not headings
    _anames = list(dict.fromkeys(
        n for n in (re.split(r"\s+[—-]\s+|\s*\(", re.sub(r"^\s*[•◦➤\-*]\s*", "", ln))[0].strip()
                    for ln in _blines) if n))
    # a long inventory is the table's job: a sentence names it, never re-lists it
    _acat, _arows = _rows_category(aff_rows), len(aff_rows) or len(_anames)
    affected_names = (", ".join(_anames) if len(_anames) <= _AFFECTED_NAMES_MAX else
                      ("%s, comprising the %d items listed under %s" % (_acat, _arows, _AI.TITLE.title())
                       if _acat else
                       "the %d affected items listed under %s" % (_arows, _AI.TITLE.title())))

    def _brief(names: str) -> str:
        """A model-written item list in a sentence: kept while short, else the
        table's pointer (the Affected Items table is the inventory)."""
        n = len([x for x in re.split(r",|\band\b|;", names or "") if x.strip()])
        return names if n <= _AFFECTED_NAMES_MAX else affected_names
    covered = [r for r in (_fire_json(raw, "fire_covered_items") or [])
               if isinstance(r, dict) and str(r.get("description") or r.get("identifier") or "").strip()]
    covered_lbl = [" – ".join(x for x in (
        str(r.get("identifier") or "").strip(),
        " ".join(x for x in (str(r.get("make") or "").strip(),
                             str(r.get("description") or "").strip()) if x)) if x)
        for r in covered]
    # The ESTIMATE as intimated is the case record's estimatedLoss (its authorised
    # override, or the surveyor's own entry when the case record holds none) and
    # nothing else: a document estimate that filled md_intimated_loss when the API
    # was blank is not it. It IS the LOSS CLAIMED row and the Insured's Claim sentence.
    _lsrc = str((prov.get("md_intimated_loss") or {}).get("source") or "")
    estimate = (fmt_money(_gc(raw.get("md_intimated_loss")))
                if _lsrc in ("website_api", "api", "authorized_override", "manual", "user", "user_saved")
                and re.search(r"\d", _gc(raw.get("md_intimated_loss"))) else "")
    # A figure or nothing: the Builder's own placeholder text is not an amount. The
    # provision is the surveyor's reserve, never computed from any other figure.
    provision_amt = (fmt_money(_gc(raw.get("fire_provision_amount")))
                     if re.search(r"\d", _gc(raw.get("fire_provision_amount"))) else "")
    # The FORMAL claim -- a figure a claim bill / claim form labels as claimed
    # (claim_bill_amount, never inferred), never the gross or assessed loss, a
    # quotation or the reserve -- with its own status when no figure is supported.
    # LOSS CLAIMED prints the case record's estimate; the formal claim stands there
    # only when the case record holds none (named for review), else it is retained.
    _bill = _gc(raw.get("claim_bill_amount")).strip()
    _bill_src = str((prov.get("claim_bill_amount") or {}).get("source") or "")
    from backend.rag.evidence_reconcile import AMOUNT_REQUIRES_CONFIRMATION as _ARC
    _chk = _fire_json(raw, "_claim_bill_check")
    _chk = _chk if isinstance(_chk, dict) else {}
    _bill_typed = _bill_src in ("manual", "user", "user_saved")
    if re.search(r"\d", _bill) and (_bill_typed or _chk.get("status") != "ARITHMETIC_DISCREPANCY"):
        loss_bill, _lb_note = fmt_money(_bill), ""
    elif re.search(r"\d", _bill) or _bill == _ARC:
        # a scanned-only figure, or a bill whose written lines and totals do not
        # reconcile: every reading stays in the record, none is printed as THE claim
        loss_bill = _ARC
        _lb_note = ("claim bill arithmetic does not reconcile (_claim_bill_check)"
                    if _chk.get("status") == "ARITHMETIC_DISCREPANCY" else
                    "the formal claim figure was read only from a scanned page")
    elif re.search(r"\bclaim\s*(?:bill|form)|\bformal\s+claim\b", " ".join(
            _json_list_value(raw.get("documents_requested"))), re.I):
        loss_bill, _lb_note = FIRE_LOSS_CLAIMED_AWAITED, "a claim bill / claim form is recorded as requested"
    else:
        loss_bill, _lb_note = FIRE_LOSS_CLAIMED_NONE, "no formal claim document on record"
    _bill_figure = bool(re.search(r"\d", loss_bill)) and not _lb_note
    # LOSS CLAIMED: the case record's estimated loss as the case record states it
    # (API display precedence keeps any document / OCR / model figure out of it);
    # none on record -> the supported formal claim, named for review; neither -> the
    # red slot, completed before a FINAL issue. Never a computed amount.
    if estimate:
        loss_claimed = rec("Loss Claimed (estimated loss, case record)", estimate, "md_intimated_loss")
    elif _bill_figure:
        loss_claimed = rec("Loss Claimed (formal claim; the case record holds no estimated loss)",
                           loss_bill, "claim_bill_amount")
    else:
        loss_claimed = rec("Loss Claimed", FIRE_USER_FILL, source="missing",
                           doc="the case record holds no estimated loss; formal claim: " + (_lb_note or loss_bill),
                           kind="user_fill")
    claim_rows = [
        ["DATE OF LOSS", rec("Date of Loss", dol or FIRE_USER_FILL, k_dol)],
        ["DATE OF INTIMATION TO US", rec("Date of Intimation", doi or FIRE_USER_FILL, k_doi)],
        # the case record's date as it stands -- no explanation is appended to it
        ["DATE OF SURVEY", rec("Date of Survey", dos or FIRE_USER_FILL, k_dos)],
        ["PLACE OF LOSS", rec("Place of Loss", place_shown or FIRE_USER_FILL,
                              "location_of_loss" if _place_api else k_place)],
        ["CAUSE OF LOSS", rec("Cause of Loss (claim details)", cause_brief or FIRE_USER_FILL, k_cause)],
        ["AFFECTED ITEMS", (rec("Affected Items", affected, source="USER",
                                doc="Report Builder edit (a human reading of the documents)",
                                kind="user_edit") if aff_edit else
                            rec("Affected Items", affected or FIRE_USER_FILL,
                                _first("affected_items_specification", "affected_item_name")))],
        ["LOSS CLAIMED", loss_claimed],
        ["PROVISION AMOUNT", rec("Provision Amount", provision_amt or FIRE_USER_FILL,
                                 "fire_provision_amount" if provision_amt else "")],
    ]
    if aff_left_out:
        rec("Affected Items: recorded but not stated damaged (left out)",
            "; ".join(aff_left_out), source="DETERMINISTIC",
            doc="fire_affected_semantics: installed / present / stored only, no harm stated",
            kind="deterministic")
    # Retained, not printed in Claim Details (the approved Fire ILA presentation):
    # every other amount role keeps its own field, provenance and audit record.
    if estimate and (_bill_figure or loss_bill == _ARC):
        _s0 = _fire_source(prov, "claim_bill_amount")
        rec("Formal claim (retained, not printed in Claim Details)", loss_bill, source=_s0[0],
            doc=_s0[1] + ("; " + _lb_note if _lb_note else ""), kind="presentation_excluded",
            evidence=_s0[3])
    for _lbl, _key, _val in (("Initial estimate (documentary)", "initial_estimate",
                              fmt_money(raw["initial_estimate"]) if raw.get("initial_estimate") else ""),
                             ("Repairer's estimate (documentary)", "repair_estimate",
                              fmt_money(raw["repair_estimate"]) if raw.get("repair_estimate") else "")):
        if _val:
            _s0 = _fire_source(prov, _key)
            rec(_lbl + " (retained, not printed in Claim Details)", _val, source=_s0[0],
                doc=_s0[1], kind="presentation_excluded", evidence=_s0[3])

    # ── Policy particulars ───────────────────────────────────────────────────
    _per = _dates_in(raw.get("policy_period"))
    period = (f"From {_per[0].strftime('%d-%m-%Y')} To {_per[-1].strftime('%d-%m-%Y')}"
              if len(_per) >= 2 else _gc(raw.get("policy_period")).strip())
    occupancy = _gc(raw.get("fire_policy_occupancy")).strip()
    if _FIRE_OCC_BLANK_RE.match(occupancy.rstrip(".")):
        occupancy = ""
    # TYPE OF SHOP: the policy's occupancy; else the insured's business as the
    # documents establish it (fire_semantic), shortened to 1-3 words.
    biz_evidence = _fire_business(sem, raw)
    shop_edit = edited("fire_type_of_shop")
    shop = shop_edit or occupancy or _fire_shop(biz_evidence)
    V["fire_type_of_shop"] = shop or FIRE_NOT_FOUND
    si_rows = [r for r in (_fire_json(raw, "fire_si_rows") or []) if isinstance(r, dict)]
    counted = fire_si_counted(si_rows)
    total = fire_si_total(si_rows)
    # TOTAL SUM INSURED is the POLICY's own printed total (policy_particulars: the
    # total in words agreeing with the same figure in digits, or a grounded total of
    # the native read); the rows the applicability engine selected add up only to
    # the APPLICABLE Sum Insured, never the policy's total.
    sel_total_txt = fmt_money(str(total)) if total is not None else ""
    _pt = prim.get("total_si") if isinstance(prim.get("total_si"), dict) else {}
    pol_total_txt = fmt_money(str(_pt.get("figure") or "")) if _pt.get("figure") else ""
    prim_items = [r for r in prim.get("items") or [] if isinstance(r, dict) and r.get("description")]
    tsi_edit = edited("fire_total_sum_insured")
    _tsc = [c for c in prim.get("total_si_conflict") or [] if isinstance(c, dict) and c.get("figure")]
    if _tsc and not pol_total_txt:
        # the policy prints totals that disagree (a schedule's policy-level figure and an
        # annexure's own total): both stated with their basis, none chosen, none summed
        pol_total_txt = ("Requires reconciliation - the policy prints " + " and ".join(
            "%s (%s)" % (fmt_money(str(c["figure"])), c.get("basis") or "printed")
            for c in _tsc) + "; neither is added to the other.")
        sel_total_txt = ""
    total_txt = (fmt_money(tsi_edit) if tsi_edit else pol_total_txt or sel_total_txt)
    unresolved_si = any(isinstance(e, dict) and e.get("list") == "sum_insured"
                        and e.get("decision") == "uncertain" and str(e.get("amount") or "").strip()
                        for e in (_fire_json(raw, "_policy_selection") or []))
    from backend.rag.repo_fill import LIMIT_KINDS as _LK
    # the applicable values are all LIMITS of indemnity (or a declared value): a
    # limit is never a sum insured and never adds up to a total
    limits_only = bool(si_rows) and total is None and all(
        str(r.get("value_kind") or "") in _LK for r in si_rows if str(r.get("amount") or "").strip())
    total_display = total_txt or (FIRE_TOTAL_SI_LIMITS if limits_only else
                                  "Requires confirmation; see the recorded policy values below."
                                  if unresolved_si else FIRE_USER_FILL)
    # The schedule's own entries for the section this loss engages (Burglary for a theft,
    # else Fire): its base Sum Insured and the additions printed with an effective date,
    # read against the date of loss (policy_particulars.fire_schedule_summary). They stand
    # in for the applicability engine's rows -- which can nest an addition under the base
    # and drop it from the total -- only while the surveyor has edited neither.
    from backend.rag.policy_particulars import fire_schedule_summary
    _sched_sec = "Burglary" if re.search(r"burglar|theft|robbery|house\s*-?\s*break", cause_brief, re.I) else "Fire"
    _sched = ({} if tsi_edit or _typed("fire_si_rows") else
              fire_schedule_summary(prim, _parse_dmy(raw.get(k_dol)) if k_dol else None, _sched_sec))
    if _sched:
        total_display = (fmt_money(_sched["total_figure"]) if _sched["total"] is not None else
                         "Requires confirmation; see the schedule entries below.")
    V["fire_total_sum_insured"] = total_display
    si_src = _fire_source(prov, "fire_si_rows")
    for r, c in zip(si_rows, counted):
        rec("Sum Insured: " + str(r.get("description") or ""),
            fmt_money(r.get("amount")), source=si_src[0],
            doc=str(r.get("source_file") or si_src[1]), kind=si_src[2],
            evidence=(str(r.get("relevance") or "") + ("" if c else
                      " (nested under a printed row - not added to the total)")).strip())
    if not si_rows:
        for r in prim_items:
            rec("Sum Insured (policy schedule): " + str(r["description"]), fmt_money(r.get("amount")),
                source="POLICY", doc=str(r.get("document") or ""), kind="deterministic",
                evidence="page %s; %s" % (r.get("page", ""), prim.get("items_method") or ""))
    if tsi_edit:
        rec("Total Sum Insured", total_txt, source="USER", doc="Report Builder edit",
            kind="user_edit")
    elif _sched:
        rec("Total Sum Insured", total_display, source="POLICY", doc=str(prim.get("source_document") or ""),
            kind="deterministic", evidence="the schedule's %s base entry + the addition in force on the date of "
            "loss (%s); the endorsement's effect requires confirmation" % (
                _sched["section"], "date of loss compared" if _sched["loss_date_compared"] else
                "no date of loss to compare"))
    elif pol_total_txt:
        rec("Total Sum Insured", total_txt, source="POLICY", doc=str(_pt.get("document") or ""),
            kind="deterministic", evidence="the policy's own printed total (%s, page %s)"
            % (_pt.get("method") or "", _pt.get("page") or ""))
    else:
        rec("Total Sum Insured", total_display,
            source="DETERMINISTIC" if total_txt or unresolved_si else "",
            doc=("recorded policy values; applicability unresolved" if unresolved_si and not total_txt
                 else "sum of the printed sum insured rows"),
            kind="deterministic" if total_txt or unresolved_si else "")
    ex_rows = [r for r in (_fire_json(raw, "fire_excess_rows") or []) if isinstance(r, dict)]
    _ex_fig = lambda r: bool(re.search(r"\d+(?:\.\d+)?\s*%|(?:rs\.?|inr|₹)\s*\d|\d{3,}", str(r.get("text") or ""), re.I))
    _ex_ref = [r for r in ex_rows if not _ex_fig(r) and re.search(
        r"excess\W+(?:\w+\W+){0,3}?(?:as\s+)?(?:stated|specified|shown|mentioned)\s+in\s+the\s+schedule",
        str(r.get("text") or ""), re.I)]
    if _ex_ref and any(_ex_fig(r) for r in ex_rows):
        for r in _ex_ref:
            rec("Excess wording (how the scheduled excess applies, not a separate excess)",
                money_in_text(str(r.get("text") or "")), source="POLICY",
                doc=str(r.get("source_file") or ""), kind="presentation_excluded",
                evidence="refers to the excess stated in the schedule; carries no figure of its own")
        ex_rows = [r for r in ex_rows if r not in _ex_ref]
    def _ex_text(v):
        return money_in_text(style_prose(collapse_source_soft_wraps(_gc(v), phrase=True)))
    ex_lines = [(f"{_fire_label(r.get('claim_type'))}: {_ex_text(r.get('text'))}"
                 if len(ex_rows) > 1 and r.get("claim_type") else _ex_text(r.get("text")))
                for r in ex_rows]
    ex_src = _fire_source(prov, "fire_excess_rows")
    for r in ex_rows:
        rec("Excess: " + str(r.get("claim_type") or ""), money_in_text(str(r.get("text") or "")),
            source=ex_src[0], doc=str(r.get("source_file") or ex_src[1]), kind=ex_src[2],
            evidence=str(r.get("relevance") or ""))
    # the policy ALSO prints a provision no decision reached and that names no scope
    # (repo_fill.undecided_general_excess): stated beside the selected one, never dropped
    from backend.rag.repo_fill import undecided_general_excess
    ex_also = undecided_general_excess(raw, ex_rows) if ex_rows else []
    for x in ex_also:
        ex_lines.append(_ex_text(x))
        rec("Excess (also recorded, no scope stated, undecided)", money_in_text(x), source="POLICY",
            doc="policy text (policy_engine/excess.py located provision)", kind="deterministic",
            evidence="REQUIRES_CONFIRMATION: on its face it applies to every claim")
    # No applicable excess selected: the policy's OWN deductible clause, quoted as
    # printed (a grounded provision of the native read -- every item it prints,
    # never a figure chosen from it); else a policy that prints NO excess is a
    # finding ("not evidenced"), and rows held back leave the choice to the
    # surveyor (red slot). Never a guessed figure.
    _sel_lists = {str(e.get("list")) for e in (_fire_json(raw, "_policy_selection") or [])
                  if isinstance(e, dict)}
    _cand_lists = {str(e.get("list")) for e in (_fire_json(raw, "_fire_candidates") or [])
                   if isinstance(e, dict)}
    ex_empty = (FIRE_EXCESS_NOT_EVIDENCED if (_sel_lists or _cand_lists)
                and "excess" not in (_sel_lists | _cand_lists) else FIRE_USER_FILL)
    if raw.get('policy_excess_inventory'):
        # the policy records excess provisions and which one applies to THIS loss is
        # not decided: the row says so, and none is picked to fill it
        ex_empty = FIRE_EXCESS_UNDECIDED
    if not ex_rows and prim.get("excess") and not raw.get('policy_excess_inventory'):
        ex_lines = [money_in_text(str(x)) for x in prim["excess"] if str(x).strip()]
        rec("Excess (policy deductible clause, as printed)", "\n".join(ex_lines), source="POLICY",
            doc=str(prim.get("source_document") or ""), kind="grounded_policy_wording")
    elif not ex_rows and prim.get("recorded_excess"):
        # No provision decided: the ones the policy prints for THIS loss's section (or for
        # every claim) are stated as printed, their applicability open; another section's
        # deductible (a Burglary excess for a storm loss) is never one of them -- it stays
        # in the record. A clause the text layer split mid-word starts at its own keyword.
        _own_sec = re.compile(r"burglar|theft|house\s*-?\s*break" if _sched_sec == "Burglary" else
                              r"\bfire\b|allied\s+perils|material\s+damage|\bstfi\b|earthquake", re.I)
        ex_lines = []
        for r in prim["recorded_excess"]:
            cond = re.sub(r"^\s*[a-z][^A-Z]{0,80}?[,;]\s*(?=(?:Excess|Deductible))", "", str(r.get("condition") or ""))
            other = bool(r.get("section_hint")) and not _own_sec.search(str(r["section_hint"]))
            if cond and not other:
                ex_lines.append(_ex_text(cond))
            rec("Excess (recorded; " + ("another section's provision, not printed)" if other else
                                        "applicability requires confirmation)"), r.get("condition"), source="POLICY",
                doc=str(prim.get("source_document") or ""), kind="deterministic",
                evidence="page %s; section: %s" % (r.get("page"), r.get("section_hint") or "none stated"))
        if ex_lines:
            ex_lines.append(FIRE_EXCESS_UNDECIDED if len(ex_lines) > 1 else
                            "Its applicability to this loss requires confirmation.")
    elif not ex_rows:
        rec("Excess", ex_empty, source="DETERMINISTIC" if ex_empty != FIRE_USER_FILL else "",
            doc=("excess provisions recorded, none decided for this loss" if ex_empty == FIRE_EXCESS_UNDECIDED
                 else "policy read: no excess / deductible printed") if ex_empty != FIRE_USER_FILL else "",
            kind="deterministic" if ex_empty != FIRE_USER_FILL else "")
    si_table = None
    if si_rows:
        # the peril or the place of loss is under reconciliation: the selected cover's
        # figures are stated, their applicability to THIS loss is not concluded
        _si_open = ("the peril and the place of loss" if loc_conflict and peril_conflict else
                    "the place of loss" if loc_conflict else "the peril" if peril_conflict else "")
        _si_head = ("Insured Item (applicability to this loss requires confirmation of %s)" % _si_open
                    if _si_open and not tsi_edit and any(
                        c and fmt_money(r.get("amount")) for r, c in zip(si_rows, counted)) else "Insured Item")
        # a row whose figure is a LIMIT / declared value says so beside its label
        si_table = {"header": [_si_head, "Sum Insured"],
                    "rows": [[_fire_label(r.get("description")) + (
                        " (%s)" % r["value_type"] if r.get("value_type")
                        and str(r.get("value_kind") or "") in _LK else ""),
                        fmt_money(r.get("amount")), not c]
                             for r, c in zip(si_rows, counted)],
                    "total": sel_total_txt}
    elif prim_items:
        # Nothing judged applicable yet: the schedule as the policy prints it, every
        # item and its own total -- a description of the policy, not a selection.
        si_table = {"header": ["Insured Item (as per policy schedule)", "Sum Insured"],
                    "rows": [[_fire_label(r["description"]), fmt_money(r.get("amount")), False]
                             for r in prim_items],
                    "total": pol_total_txt}
    if _sched:
        # every entry as the schedule prints it; an addition dated after the loss is shown
        # and marked, never counted
        si_table = {"header": ["Insured Item (as per policy schedule)", "Sum Insured"],
                    "rows": [[_fire_label(r["description"]) + (
                        "" if r["in_force"] else " — effective after the date of loss; not in force on that date"),
                        fmt_money(r["figure"]), False] for r in _sched["rows"]],
                    "total": fmt_money(_sched["total_figure"]) if _sched["total"] is not None else None}
        for r in _sched["rows"]:
            rec("Sum Insured (policy schedule): " + str(r["description"]), fmt_money(r["figure"]), source="POLICY",
                doc=str(r.get("document") or prim.get("source_document") or ""), kind="deterministic",
                evidence="page %s; %s" % (r.get("page", ""), "in force on the date of loss" if r["in_force"]
                                         else "effective after the date of loss - not counted"))
    si_recorded = False
    if si_table is None:
        # No row judged applicable and no schedule table: the Sum Insured values the
        # policy records, each labelled with its own section -- never a blank slot
        # beside source-supported values, never one of them chosen as THE figure.
        _rec = [e for e in (_fire_json(raw, "_policy_selection") or []) if isinstance(e, dict)
                and e.get("list") == "sum_insured" and e.get("decision") == "uncertain"
                and str(e.get("amount") or "").strip()]
        _seen_si = set()
        _rows_si = []
        for e in _rec:
            _sec = re.sub(r"\s+", " ", str(e.get("section") or "")).strip()
            _nm = re.sub(r"\s+", " ", str(e.get("name") or "")).strip()
            from backend.rag.repo_fill import si_value_type
            _lbl = _fire_label(f"{_sec} — {_nm}" if _sec and _nm and _sec.lower() not in _nm.lower()
                               else (_nm or _sec)) + f" ({si_value_type(e)})"
            if (_lbl, str(e.get("amount"))) not in _seen_si:
                _seen_si.add((_lbl, str(e.get("amount"))))
                _rows_si.append([_lbl, fmt_money(e.get("amount")), False])
        if _rows_si:
            si_table = {"header": ["Insured Item / Section (as recorded in the policy; applicability "
                                   "to this loss requires confirmation)", "Sum Insured"],
                        "rows": _rows_si, "total": None}
            si_recorded = True
    # The schedule states its TOTAL only (no item-wise / location-wise row): the total is
    # never presented as an insured item, nor as the Sum Insured of the affected property.
    _loc = prim.get("location_scope") if isinstance(prim.get("location_scope"), dict) else {}
    si_total_only = (FIRE_SI_TOTAL_ONLY.format(scope=(
        " for the %d locations covered under the policy" % _loc["count"] if _loc.get("count") else ""))
        if si_table is None and not si_rows and not prim_items and pol_total_txt else "")
    if si_total_only:
        rec("Sum Insured", si_total_only, source="POLICY", doc=str(_pt.get("document") or ""),
            kind="deterministic", evidence="the policy prints its total only (page %s)%s" % (
                _pt.get("page") or "", "; %s" % _loc.get("text") if _loc.get("text") else ""))
    # CO-INSURANCE as the schedule prints it (policy_particulars.coinsurance): each
    # insurer's share; only when the policy states one.
    _coins = [c for c in prim.get("coinsurance") or [] if isinstance(c, dict) and c.get("share")]
    coins_txt = "\n".join("%s%s: %s" % (re.sub(r"\s+", " ", str(c.get("insurer") or "")).strip(),
                                         " (own share)" if c.get("own_share") else "", c["share"])
                          for c in _coins)
    if coins_txt:
        rec("Co-insurance", coins_txt, source="POLICY", doc=str(prim.get("source_document") or ""),
            kind="deterministic", evidence="the schedule's co-insurance details (page %s)"
            % (_coins[0].get("page") or ""))
    # RELATED POLICIES: every other policy supplied with, or named for, this loss --
    # each with its own number, claim, period and Sum Insured, never added to the
    # primary's; a cover the primary schedule also lists is flagged, not allocated.
    rel_lines: List[str] = []
    for r in related:
        _rt = _smart_caps(str(r.get("policy_type") or "Related policy"), True).strip()
        _rper = _dates_in(r.get("policy_period"))
        _rsi = (r.get("total_si") or {}) if isinstance(r.get("total_si"), dict) else {}
        line = (f"{_rt} No. {r['policy_no']}"
                + (f" (Claim No. {r['claim_no']})" if r.get("claim_no") else "")
                + (f"; Period: {_rper[0].strftime('%d-%m-%Y')} to {_rper[-1].strftime('%d-%m-%Y')}"
                   if len(_rper) >= 2 else "")
                + (f"; Sum Insured: {fmt_money(str(_rsi['figure']))}" if _rsi.get("figure") else "")
                + ". A separate policy, " + str(r.get("relationship") or "related to this loss")
                + "; its Sum Insured is not added to that of the policy above.")
        for ov in r.get("overlap") or []:
            line += (f" The policy above also lists ‘{_gc(ov.get('primary_item'))}’ "
                     f"(Sum Insured {fmt_money(str(ov.get('primary_si') or ''))}): possible concurrent "
                     f"cover for the same property, subject to confirmation and allocation.")
        rel_lines.append(line)
        rec("Related policy " + str(r["policy_no"]), line, source="POLICY+CLAIM DOCUMENT",
            doc=str(r.get("source_document") or "") or "claim correspondence", kind="deterministic",
            evidence=str(r.get("claim_no_basis") or ""))
    # The related-policy lines are a derived Builder field like the others: the
    # composed lines while untouched, the surveyor's lines once edited.
    rel_edit = edited("fire_related_policies")
    if rel_edit:
        rel_lines = [ln.strip() for ln in rel_edit.split("\n") if ln.strip()]
        rec("Related policies", "\n".join(rel_lines), source="USER", doc="Report Builder edit",
            kind="user_edit")
    V["fire_related_policies"] = "\n".join(rel_lines)
    # Keep the applicable excess visibly attached to Policy Particulars before
    # the nested SI table continues onto the following page.
    pol_rows = [
        {"label": "POLICY TYPE & NO.", "value": policy_tn},
        {"label": "INSURER", "value": "\n".join(ins_lines) or FIRE_USER_FILL, "bold_first": bool(ins_lines)},
        {"label": "INSURED", "value": "\n".join(insd_lines) or FIRE_USER_FILL, "bold_first": bool(insd_lines)},
        {"label": "PERIOD OF INSURANCE", "value": rec("Period of Insurance", period or FIRE_USER_FILL, "policy_period")},
        {"label": "TYPE OF SHOP", "value": (
            rec("Type of Shop", shop, source="USER", doc="Report Builder edit",
                kind="user_edit") if shop_edit else
            rec("Type of Shop", shop, "fire_policy_occupancy") if occupancy else
            rec("Type of Shop", shop, source="LLM", doc=("fire_semantic.insured_business_short" if str(sem.get("insured_business_short") or "").strip()
                     else "about_the_insured") + " (insured business as the documents state it)", kind="llm_phrase+deterministic_short")
            if shop else rec("Type of Shop", FIRE_NOT_FOUND))},
        {"label": "EXCESS", "value": "\n".join(ex_lines + (
            [FIRE_EXCESS_WHICH] if ex_also else
            [FIRE_EXCESS_CONDITIONAL] if ex_rows and (loc_conflict or peril_conflict) else []))
            or ex_empty},
        {"label": "TOTAL SUM INSURED", "value": total_display},
        {"label": "SUM INSURED", "value": (FIRE_SI_RECORDED if si_recorded else "") if si_table
                                          else (si_total_only or FIRE_USER_FILL), "table": si_table},
    ] + ([{"label": "SUM INSURED OF THE AFFECTED LOCATION", "value": FIRE_SI_LOCATION}]
         if _sched and _sched["location_reference"] else []) + (
        [{"label": "CO-INSURANCE", "value": coins_txt}] if coins_txt else [])
    # the recorded values stand in for a missing schedule table; beside the schedule's own
    # entries they would state the same figures twice (they stay in the Builder and the audit)
    if raw.get('policy_reference_values') and not si_recorded and not _sched:
        pol_rows.append({'label': 'RECORDED POLICY VALUES — APPLICABILITY REQUIRES CONFIRMATION',
                        'value': str(raw['policy_reference_values'])})
    if raw.get('policy_excess_inventory'):
        # The recorded provisions are policy reference for the surveyor (Report
        # Builder, audit, policy reasoning): retained, not printed as a row of the
        # Fire ILA. The EXCESS row above states the applicable one, or that it
        # requires confirmation.
        _s0 = _fire_source(prov, "policy_excess_inventory")
        rec("Excess provisions recorded in the policy (retained, not printed)",
            raw['policy_excess_inventory'], source=_s0[0] or "POLICY", doc=_s0[1],
            kind="presentation_excluded", evidence=_s0[3])
    rec("Insured", "\n".join(insd_lines) or FIRE_USER_FILL, "insured")

    # ── Preamble ─────────────────────────────────────────────────────────────
    premises = re.sub(r"^the\s+", "", str(sem.get("affected_premises") or "").strip(), flags=re.I)
    # a premises phrase the place itself already states ('utilities area near ETP' at
    # 'Utilities Area, Near ETP, Phillaur') is not said twice
    _pw = set(re.findall(r"[a-z0-9]+", premises.lower())) - {"insured", "insureds", "s", "the", "of", "its"}
    if _pw and place and _pw <= set(re.findall(r"[a-z0-9]+", place.lower())):
        premises = "affected property"
    # Where WE inspected: the place of loss, unless the property was surveyed
    # somewhere else (fire_survey_location) -- then that place, by name. While the
    # claim documents place the INCIDENT elsewhere than the recorded place of loss
    # (loc_conflict), the incident premises' name ('the affected godown') is never
    # attached to that address: the inspection is of the affected property there.
    where = (f"the affected property at “{survey_loc}”" if survey_loc else
             (f"the affected property at “{place}”" if loc_conflict and place else
              f"the {premises or 'affected premises'} situated at "
              f"{('“' + place + '”') if place else _FIRE_SLOT}"))
    # The wording follows the KIND of loss the evidence records (repo_fill.
    # loss_kind): cash reported stolen is not "physical inspection of the
    # affected property" and there are no "photographs evidencing the damage".
    from backend.rag.repo_fill import loss_kind, PHYSICAL_DAMAGE, MIXED_LOSS, NON_PHYSICAL_LOSS
    lkind = loss_kind(raw)
    physical = lkind in (PHYSICAL_DAMAGE, MIXED_LOSS)
    if not physical:
        _at = survey_loc or place
        where = f"“{_at}”" if _at else _FIRE_SLOT
    # The INSTRUCTION as evidenced: 'vide email dated' only for the appointing mail's
    # own date; the case record's appointment date is a date, not a mail; the
    # intimation date is neither.
    appoint = appoint_mail or appoint_rec
    # WHO we met: the persons a meeting / inspection record documents (survey_attendees),
    # else the insured -- never the case record's loss contact
    from backend.rag.repo_fill import ATTENDEES_KEY as _AK
    from backend.rag.statement_fidelity import _attendee_text
    _met = [a for a in (_fire_json(raw, _AK) or []) if isinstance(a, dict) and a.get("name")]
    _ins_bare = re.sub(r"^M/s\.?\s*", "", insured_name if insured_name != FIRE_USER_FILL else "")
    _met_txt = [_attendee_text(a, _ins_bare) for a in _met]
    presence = ("in the presence of " + (_met_txt[0] if len(_met_txt) == 1 else
                                         "; ".join(_met_txt[:-1]) + "; and " + _met_txt[-1])
                if _met_txt else "in the presence of the insured")
    _instr = ("Pursuant to the instructions received from your office vide email dated %s, " % appoint_mail
              if appoint_mail else
              "Pursuant to the instructions received from your office on %s, " % appoint_rec
              if appoint_rec else "Pursuant to the instructions received from your office, ")
    p1 = (_instr + "we contacted the insured and upon mutual confirmation, "
          + (f"we carried out physical inspection of {where} on " if physical else
             f"we carried out the survey at {where} on ")
          + f"{dos or _FIRE_SLOT}, {presence}.")
    # CHRONOLOGY: an instruction dated AFTER the survey did not cause it. The two
    # facts are stated in their own order and nothing is said about how the survey
    # was arranged before the formal appointment (no earlier instruction is invented).
    _dos_d = _fire_date_list(raw.get(k_dos)) if k_dos else []
    _doi_d = _parse_dmy(appoint) if appoint else None
    survey_before_instruction = bool(_dos_d and _doi_d and min(_dos_d) < _doi_d)
    if survey_before_instruction:
        p1 = ((f"We carried out physical inspection of {where} on " if physical else
               f"We carried out the survey at {where} on ")
              + f"{dos}, {presence}. The formal appointment from your "
                f"office was received " + (f"vide email dated {appoint_mail}." if appoint_mail
                                          else f"on {appoint_rec}."))
    # SURVEY VISITS: with two or more established (survey_visits), the later attendances are
    # stated in date order after the first -- one visit (or none) leaves the paragraph as it was
    _later = [v for v in _visits_of(raw)
              if not ({tuple(d) for d in v.get("dates") or []}
                      & {(x.year, x.month, x.day) for x in _dos_d})] if len(_visits_of(raw)) >= 2 else []
    if _later and _dos_d:
        _ds = [v["display"] for v in _later]
        p1 += " Subsequently, we visited the %s again on %s." % (
            "affected property" if (survey_loc or loc_conflict or not physical) else (premises or "affected premises"),
            _ds[0] if len(_ds) == 1 else ", ".join(_ds[:-1]) + " and " + _ds[-1])
    if "date_of_survey" in chronology_discrepancies:
        # An API survey date is retained in Claim Details, but a conflicting
        # meeting record cannot support the template's assertion of attendance
        # on that API date, mutual confirmation or the insured's presence.
        p1 = (_instr + "the case record lists the survey date as %s. " % dos
              + "The documentary chronology differs (see Observations & Findings); "
                "physical attendance on the recorded date requires surveyor confirmation.")
    p3 = _FIRE_PREAMBLE_P3 if physical else _FIRE_PREAMBLE_P3_NONPHYS
    p2 = fire_survey_acts(raw, report, physical, lkind == NON_PHYSICAL_LOSS)
    pre_edit = edited("fire_preamble")
    preamble = ([""] if _cleared("fire_preamble") else
                paras_of(pre_edit) if pre_edit else [p for p in (p1, p2, p3) if p])
    V["fire_preamble"] = "\n\n".join(preamble)
    if pre_edit or _cleared("fire_preamble"):
        rec("Preamble", V["fire_preamble"], source="USER", doc="Report Builder edit",
            kind="user_edit")
    else:
        rec("Preamble paragraph 1", p1, source="DETERMINISTIC", doc="template + "
            + ("the appointing mail's own date (%s, page %s)" % (_mails[0].get("document"), _mails[0].get("page"))
               if appoint_mail else "the case record's date of appointment" if appoint_rec
               else "no appointment date on record")
            + ", survey date, " + ("survey location" if survey_loc else "place of loss")
            + (" + affected premises (LLM)" if premises and not survey_loc and physical else "")
            + "; wording for loss kind " + lkind + " (cause / loss nature / affected items)"
            + ("; survey dated BEFORE the formal appointment: stated in date order, no "
               "causal 'pursuant to' wording" if survey_before_instruction else ""),
            kind="deterministic" + ("+llm_phrase" if premises and not survey_loc and physical else ""))

    # ── Narrative sections ──────────────────────────────────────────────────
    about = [p.strip() for p in _vary_we(_about_scrub(strip_heading_for(
        "about_the_insured", _gc(raw.get("about_the_insured"))))).split("\n\n") if p.strip()]
    if about and not _typed("about_the_insured"):
        # the Fire ILA's PRESENTATION of the shared narrative (its copy here and the
        # Builder's, never the stored COMMON value an Engineering report also reads): a
        # shouted address / name segment takes natural capitalisation, as in every Fire
        # prose section; the surveyor's own text prints as typed
        about = [deshout_segments(p, keep=_STYLE_KEEP.get()) for p in about]
        V["about_the_insured"] = "\n\n".join(about)
    rec("About the Insured", "\n\n".join(about) or FIRE_USER_FILL, "about_the_insured" if about else "")
    circ = _fire_drop_title(_fire_paras(raw.get("fire_circumstances"), _typed("fire_circumstances")),
                            "CIRCUMSTANCES OF LOSS")
    rec("Circumstances of Loss", "\n\n".join(circ) or FIRE_USER_FILL, "fire_circumstances" if circ else "")
    # ── CONSTRUCTION / NEWSPAPER CUTTING / POLICE REPORT (fire_sections) ────
    # Evidence-led sections: their own model-written text (or the surveyor's), else BLANK -- the
    # heading stays with one empty, editable line; never a placeholder or a claim that nothing
    # exists. Located evidence left unnarrated is a review item (fire_sections.findings).
    from backend.rag import fire_sections as _FSn

    def _evidence_section(key, label, *alt_titles):
        if _cleared(key):
            rec(label, "", source="USER", doc="Report Builder intentional blank", kind="user_edit")
            return []
        paras = _fire_drop_title(_fire_paras(raw.get(key), _typed(key)), _FSn.TITLES[key], *alt_titles)
        if paras:
            rec(label, "\n\n".join(paras), key)
            return paras
        st = _FSn.load(raw.get(_FSn.FACTS_KEY[key])).get("status")
        rec(label, "", source="blank", kind="evidence_blank", doc={
            _FSn.NO_EVIDENCE: "no such evidence is located in the documents on record",
            _FSn.OK: "the answer supplied no narrative; review any located source passages",
            _FSn.UNGROUNDED: "the AI answer cited nothing located in the documents - withheld",
            _FSn.FAILED: "the AI step for this section did not complete - prepare the narrative again",
            _FSn.UNPARSED: "the AI answer was not usable - prepare the narrative again"}.get(
                st, "not prepared: the narrative predates this section (prepare it again to write it)"))
        return []
    construction = _evidence_section(_FSn.CONSTRUCTION_KEY, "Construction")
    # ── STATEMENT OF EYEWITNESS (statement_fidelity: the statement contract) ──
    # A genuine statement ALWAYS keeps its section, in the required place: the
    # COMPLETE English text between Quote and Unquote (its own words, or its
    # complete translation -- never a summary). A text not yet verified against its
    # source prints as a labelled DRAFT (the note sits OUTSIDE the quotation); an
    # incomplete one says what is missing; a statement on record with no
    # transcription says so. A FINAL issue waits for the review (release gate).
    # The introduction names the maker as the statement records them and its date --
    # never that we met or recorded anyone, never that the maker saw the ignition.
    from backend.rag import statement_fidelity as _SF
    _deleted_keys = set()
    for _dk in ((report or {}).get("deleted_fields") or {}).values():
        _deleted_keys.update(_dk or [])
    _narr_hidden = "3. REPORT NARRATIVE" in {str(h) for h in ((report or {}).get("hidden_sections") or [])}
    s_views = _SF.statement_views(raw, prov, deleted=_deleted_keys, hidden=_narr_hidden)
    stmt_blocks: List[Dict[str, Any]] = []
    s_review: List[Dict[str, Any]] = []
    _quote_findings: List[Dict[str, Any]] = []
    author = _gc(raw.get("fire_statement_by")).split("\n")[0].strip().rstrip(".,;")
    if author:
        rec("Statement given by", author, "fire_statement_by")
    else:
        rec("Statement given by", "", source="not stated",
            doc="the statement does not record its author; the survey contact is not assumed",
            kind="deterministic")
    for v in s_views:
        srec = v["record"]
        sdoc = str(srec.get("source_document") or "")
        s_review.append({k: v.get(k) for k in ("index", "key", "intro_key", "content", "verification",
                                                "markers", "holes", "removed", "stale_summaries",
                                                "approval", "approval_rejected", "draft")}
                        | {"statement_id": _SF.record_id(srec), "source_document": sdoc,
                           "source_pages": str(srec.get("source_pages") or ""),
                           "page_count": srec.get("page_count") or "",
                           "source_language": str(srec.get("source_language") or ""),
                           "speaker_role": str(srec.get("speaker_role") or ""),
                           "statement_date": str(srec.get("statement_date") or ""),
                           "contract": str(srec.get("contract") or ""),
                           "missing_pages": srec.get("missing_pages") or [],
                           "transcription_original": str(srec.get("transcription_original") or ""),
                           "unreadable_spans": srec.get("unreadable_spans") or [],
                           # what an explicit approval is bound to (the Builder writes
                           # these into the review record; the backend re-validates)
                           "source_hash": str(srec.get("source_hash") or ""),
                           "transcription_sha": _SF.text_sha(srec.get("transcription_original")),
                           "translation_sha": _SF.text_sha(v["text"]),
                           "blockers": [{"code": c, "detail": d} for c, d in v["blockers"]],
                           "fidelity": {k: x for k, x in (srec.get("fidelity") or {}).items()
                                        if k != "draft_marked"}})
        if v["removed"]:
            rec("Statement of Eyewitness (%s)" % sdoc, "", source="USER", doc="removed / emptied in the "
                "Report Builder - a genuine statement is on record (release blocked)", kind="user_edit")
            continue
        if v["index"] is None:
            # on record, never transcribed: the section stays, with the status -- no
            # empty Quote / Unquote and no reconstructed text
            stmt_blocks.append({"intro": ["A written statement is recorded in the documents on record; "
                                          "its complete text has not yet been transcribed and translated."],
                                "note": ["Statement text awaited — requires transcription and translation "
                                         "from the source."], "quote": [], "content": v["content"]})
            rec("Statement of Eyewitness", "", source="DETECTED_NOT_TRANSCRIBED", doc=sdoc,
                kind="status", evidence="signals: " + ", ".join(v.get("signals") or []))
            continue
        # the AKG introduction: the persons a meeting / inspection record documents as met
        # (repo_fill.survey_attendees -- never a contact or an official a mail names), and
        # the maker as the statement records them ('recorded' only when the maker was met at
        # the survey and the statement taken there, else 'obtained'). A record that names no
        # maker borrows the statement's own extracted author (fire_statement_by).
        from backend.rag.repo_fill import ATTENDEES_KEY, statement_recorded_at_survey
        from backend.rag.evidence_reconcile import _word_seen as _ws_seen
        # (several makers on record: a record naming none never borrows another's)
        _mrec = dict(srec, speaker_role=srec.get("speaker_role") or (author if " / " not in author else ""))
        _mk = _SF.maker_name_latin(_mrec).lower().split()
        _att = [a for a in (_fire_json(raw, ATTENDEES_KEY) or []) if isinstance(a, dict) and a.get("name")]
        _att = [dict(a, statement_maker=bool(_mk) and all(
            any(_ws_seen(w, {x}) for x in _mk) for w in str(a["name"]).lower().split())) for a in _att]
        _maker_att = next((a for a in _att if a["statement_maker"]), None)
        _recorded = bool(_maker_att) and statement_recorded_at_survey(
            raw, dict(_maker_att, statement_date=srec.get("statement_date") or ""))
        auto = [_SF.introduction(_mrec, _att, insured_name, recorded=_recorded,
                                 first=not stmt_blocks, text=v["text"])]
        intro_e = edited(v["intro_key"])
        V[v["intro_key"]] = intro_e or "\n".join(auto)
        intro = [ln.strip() for ln in (intro_e or "\n".join(auto)).split("\n") if ln.strip()]
        quote = _fire_statement_paras(v["text"])
        # the quotation is the statement record's own text: no later pass (casing, money /
        # date formatting, repeat removal, the cause guard) may change a word of it. A
        # surveyor's edit is theirs (the statement gate re-reviews it).
        _rec_txt = str(srec.get("translation_english") or "")
        if str(srec.get("source_language") or "").lower().startswith("english") and v.get("verification") == _SF.AUTO_VERIFIED and not v.get("edited") and _rec_txt.strip() and \
                re.sub(r"\s+", "", " ".join(quote)) != re.sub(r"\s+", "", _rec_txt):
            from backend.rag import fire_evidence as _FEq
            _quote_findings.append({
                "check": 12, "code": "QUOTATION_ALTERED", "section": "statement",
                "detail": "the quoted statement of %s differs from the statement record's own text" % (sdoc or "record"),
                "severity": _FEq.severity("QUOTATION_ALTERED"), "category": "Statement quotation",
                "action": _FEq._RULES["QUOTATION_ALTERED"][2], "text": " ".join(quote)[:600],
                "values": [], "evidence": [{"document": sdoc, "label": "statement record",
                                            "page": str(srec.get("source_pages") or "") or None}]})
        english = str(srec.get("source_language") or "").lower().startswith("english")
        notes = []
        if v["content"] == _SF.INCOMPLETE and v["verification"] != _SF.HUMAN_APPROVED:
            _mp = ", ".join(str(p) for p in srec.get("missing_pages") or [])
            notes.append(("Incomplete transcription — page(s) %s of the source have not been transcribed; "
                          "the text below is not the complete statement." % _mp) if _mp else
                         "Incomplete — part of the statement is missing from the source as supplied or from "
                         "its transcription (marked in the text); the text below is not the complete statement.")
        if v["content"] == _SF.UNACCOUNTED and v["verification"] != _SF.HUMAN_APPROVED:
            notes.append("Completeness not established — whether the text below covers the whole "
                         "source has not been checked.")
        # Uncertainty stays at its exact position in the quotation and in the
        # statement/release review. Do not add a client-facing count notice.
        # An unverified text is NOT labelled in the printed report (the AKG layout): its review
        # state stays in the block, the Builder's Statement review and the release gate, which
        # refuses a FINAL issue until the explicit approval -- never an approval by omission.
        # Completeness / translation review states are internal (Builder Statement review and
        # the release gate, which still refuses FINAL): never printed in the issued narrative.
        stmt_blocks.append({"intro": intro, "note": [], "review_notes": notes, "quote": quote,
                            "content": v["content"],
                            "intro_edited": bool(intro_e),
                            "label": ("Statement of " + _SF.maker_description(_mrec, insured_name, v["text"]) + ":"
                                      if _SF.maker_description(_mrec, insured_name, v["text"])
                                      else "Statement %d (maker not identified):" % (len(stmt_blocks) + 1)),
                            "verification": v["verification"], "draft": bool(v["draft"]),
                            "statement_id": _SF.record_id(srec)})
        rec("Statement of Eyewitness" + (" %d" % (v["index"] + 1) if v["index"] else ""), "\n\n".join(quote),
            source=("USER" if v["edited"] else "CLAIM DOCUMENT"), doc=sdoc,
            kind=("verbatim_transcription" if english else "complete_translation")
                 + ("; draft - pending source verification" if v["draft"] else
                    "; verified (%s)" % v["verification"].lower()),
            evidence="pages %s; language %s; maker %s; content %s%s%s" % (
                srec.get("source_pages") or "?", srec.get("source_language") or "?",
                srec.get("speaker_role") or "not stated", v["content"],
                ("; approved by %s on %s" % (v["approval"].get("reviewed_by"), v["approval"].get("reviewed_at"))
                 if v["approval"] else ""),
                ("; unreadable: " + ", ".join(v["markers"])) if v["markers"] else ""))
        rec("Statement attribution" + (" %d" % (v["index"] + 1) if v["index"] else ""), "\n".join(intro),
            source=("USER" if intro_e else "DETERMINISTIC"),
            doc=("Report Builder edit" if intro_e else "the statement record (maker / role / date as "
                 "the statement itself records them)"), kind=("user_edit" if intro_e else "deterministic"))
    if not s_views:
        rec("Statement of Eyewitness", "", source="omitted",
            kind="no statement in the documents" if _SF.container(raw.get(_SF.STATEMENT_KEY)).get("contract")
            or raw.get(_SF.STATEMENT_KEY) else "no statement record")
    from backend.rag.fire_ila_statement import compose as _statement_compose
    for _block, _view in zip(stmt_blocks, [v for v in s_views if not v.get("removed")]):
        if _view.get("index") is None:
            continue
        _presentation_maker = dict(_view['record'], speaker_role=_view['record'].get('speaker_role') or (author if ' / ' not in author else ''))
        _presentation = _statement_compose(dict(_view,
            maker_description=_SF.maker_description(_presentation_maker, insured_name, _view.get('text') or ''),
            source_reviews=_FII.obj(raw.get('_fire_ila_source_reviews'), [])))
        _block.update({k: _presentation[k] for k in ("quote", "quote_markers", "representation", "title")})
        if not _block.get("intro_edited"):
            # Retain the evidence-aware AKG introduction for earlier records.
            # Classification remains explicit; names/attendance/recording are
            # supplied only by the existing statement/meeting evidence path.
            if _presentation["legacy_layout"]:
                _block["intro"] = [_presentation["title"] + ". " + " ".join(_block["intro"])]
            else:
                _block["intro"] = _presentation["intro"]
        # The translation / transcription status is a review state (Builder Statement review,
        # release gate), never a printed note in the issued narrative.
        _block["review_notes"] = list(dict.fromkeys((_block.get("review_notes") or [])
                                                    + _presentation["note"]))
        # an APPROVED translation still says it is one (a fidelity label, not a review state)
        _block["note"] = [n for n in _presentation["note"] if n == "English translation."]
        _block["source_document"] = _view["record"].get("source_document")
        _block["logical_page_order"] = _presentation["logical_page_order"]
        _block["page_order_basis"] = _presentation["page_order_basis"]
        _block["statement_tables"] = _presentation["tables"]
        if _view.get("key"):
            # Legacy quote entries are display lines, not stored paragraphs.
            # Preserve their exact underlying text, including manual line breaks;
            # retain the separate page-aligned/table presentation contract.
            V[_view["key"]] = (_view.get("text") or "") if (_presentation["legacy_layout"] or _presentation["tables"] and (
                _view.get("approval") or str(_view["record"].get("source_language") or "").lower().startswith("english"))) else "\n\n".join(_presentation["quote"])
        _review = next((x for x in s_review if x.get("key") == _view.get("key")), None)
        if _review is not None:
            _review.update(classification=_presentation["title"], representation=_presentation["representation"],
                           logical_page_order=_presentation["logical_page_order"],
                           page_order_basis=_presentation["page_order_basis"],
                           source_original_full=_presentation["source_text"],
                           presentation_issues=_presentation["issues"])
        for _issue in _presentation["issues"]:
            _quote_findings.append(_FII.diagnostic(_issue, "statement",
                "Statement presentation requires source review: " + _issue,
                [{"document": _view["record"].get("source_document"),
                  "page": _view["record"].get("source_pages")}],
                "critical" if _issue in ("STATEMENT_TRANSLATION_SEGMENT_MISSING", "STATEMENT_SOURCE_SEGMENTS_UNAVAILABLE") else "major"))
    V["_statement_review"] = json.dumps(s_review, ensure_ascii=False)
    news_police = _evidence_section(_FSn.NEWS_KEY, "Newspaper Cutting / Police Report",
                                    "NEWSPAPER CUTTING", "POLICE REPORT", "NEWSPAPER CUTTING/POLICE REPORT")
    nature = _fire_drop_title(_fire_paras(raw.get("fire_nature_extent"), _typed("fire_nature_extent")),
                              "NATURE & EXTENT OF DAMAGE",
                              "NATURE AND EXTENT OF DAMAGE")
    rec("Nature & Extent of Damage", " ".join(nature) or FIRE_USER_FILL, "fire_nature_extent" if nature else "")
    obs = [re.sub(r"^\s*[•➤◦\-*]\s*", "", ln).strip()
           for ln in strip_heading_for("fire_observations", _gc(raw.get("fire_observations"))).split("\n")
           if ln.strip()]
    obs = [o for o in obs if o]
    if aff_rows:
        # the item inventory is the AFFECTED ITEMS table, never an observation
        obs, _inv = _AI.drop_inventory(obs)
        if _inv:
            rec("Observations: item inventory moved to the Affected Items table",
                " ".join(_inv), source="DETERMINISTIC",
                doc="affected_items.drop_inventory", kind="deterministic")
    rec("Observations & Findings (LLM bullets)", "\n".join(obs) or "", "fire_observations" if obs else "")
    stock = {k: _gc(raw.get(f"fire_stock_{k}")).strip() for k in ("total", "damaged", "safe")}
    stock_line = ""
    # The damage word follows the SOURCED peril: "burnt" only for a fire loss.
    from backend.rag.narrative_guard import damage_word as _dmg_word
    _dw = _dmg_word(raw)
    if stock["total"] and (stock["damaged"] or stock["safe"]):
        stock_line = (f"The stock statement indicated total stock of {fmt_money(stock['total'])} "
                      f"prior to the incident"
                      + (f", of which stock valued at {fmt_money(stock['damaged'])} was "
                         f"reported {_dw}" if stock["damaged"] else "")
                      + ((" while" if stock["damaged"] else ", of which") + f" stock valued at "
                         f"{fmt_money(stock['safe'])} remained safe/unaffected" if stock["safe"] else "")
                      + ".")
    elif stock["damaged"] or stock["safe"]:
        stock_line = ("The stock statement indicated stock valued at "
                      + " and stock valued at ".join(
                          f"{fmt_money(v)} as {w}" for v, w in (
                              (stock["damaged"], _dw), (stock["safe"], "safe/unaffected")) if v)
                      + ".")
    if stock_line:
        obs.append(stock_line)
        rec("Observations: stock comparison", stock_line, source="DETERMINISTIC",
            doc=str((prov.get("fire_stock_damaged") or prov.get("fire_stock_total")
                     or {}).get("source") or "").replace("repo:", ""),
            kind="deterministic")
    conflict_line = _fire_conflict_line(conflicts)
    if conflict_line:
        obs.append("The affected equipment's technical rating remains subject to verification.")
        rec("Observations: differing ratings", conflict_line, source="DETERMINISTIC",
            doc="the claim documents' own item values (fire_spec_conflicts)"
                + ("; ratings verified by the surveyor applied" if aff_edit else ""),
            kind="deterministic")
    date_line = _event_dispute_line(raw)
    if date_line:
        obs.append("The recorded event dates require reconciliation before the chronology can be confirmed.")
        rec("Observations: differing event dates", date_line, source="DETERMINISTIC",
            doc="the claim documents' own dates of the same event (_event_readings)",
            kind="deterministic")
    for key, line in chronology_discrepancies.items():
        # a date discrepancy is a release-review item (fire_ila_quality.findings), never a
        # printed observation: it names source files and is diagnostic, not a survey finding
        rec("Chronology discrepancy: " + key, line, source="DETERMINISTIC",
            doc="case record and retained _event_facts (same event only)",
            kind="discrepancy_review")
    # an automatic line with no identifiable subject is never printed
    obs = [o for o in obs if not re.match(r"^Its\s+(?:physical\s+)?condition\b", o, re.I)]
    # The FINAL list is the section: a bullet the surveyor deleted (or a
    # deterministic line they corrected) must not come back.
    from backend.rag import fire_ila_contract as _FIC
    obs_edit = edited("fire_observations_final")
    _obs_groups, _obs_held = [], []
    if obs_edit or _cleared("fire_observations_final"):
        obs, _obs_groups = _FIC.parse_points(obs_edit)
        rec("Observations & Findings", "\n".join(obs), source="USER",
            doc="Report Builder edit", kind="user_edit")
    else:
        # at most ten numbered points; visit-wise only with two or more verified AKG visits
        _op = _FIC.observation_points(obs, _visits_of(raw))
        obs, _obs_groups, _obs_held = _op["items"], _op["groups"], _op["held"]
        if _obs_held:
            rec("Observations: held over the %d-point limit (not printed)" % _FIC.MAX_POINTS,
                "\n".join(_obs_held), source="DETERMINISTIC", doc="fire_ila_contract.observation_points",
                kind="review_held")
    V[_FIC.HELD_OBSERVATIONS_KEY] = json.dumps(_obs_held, ensure_ascii=False)
    # A surveyor's own Observations text is printed AS TYPED -- its numbering, bullets,
    # punctuation and blank lines; the parsed points above only feed the consistency checks.
    # The automatic numbered / visit-wise form is for generated points alone.
    _obs_typed = str(obs_edit or "").strip("\n") if obs_edit else ""
    V["fire_observations_final"] = ("" if _cleared("fire_observations_final") else
                                   _obs_typed or _FIC.render_points(obs, _obs_groups) or FIRE_USER_FILL)

    # ── Policy purview ───────────────────────────────────────────────────────
    ppc = _fire_drop_title(_fire_paras(raw.get("fire_pp_cause"), _typed("fire_pp_cause")), "CAUSE OF LOSS")
    rec("Purview: Cause of Loss", "\n\n".join(ppc) or FIRE_USER_FILL, "fire_pp_cause" if ppc else "")
    d_loss, validity = _parse_dmy(raw.get(k_dol)) if k_dol else None, FIRE_USER_FILL
    if d_loss and len(_per) >= 2:
        _dur = _fire_duration(raw.get("fire_time_of_loss"))
        _ds = d_loss.strftime("%d-%m-%Y")
        validity = ((f"The subject incident of loss occurred in the {_dur} of {_ds}" if _dur
                     else f"The subject incident of loss occurred on {_ds}")
                    + f", while the policy period is valid from {_per[0].strftime('%d-%m-%Y')} "
                      f"to {_per[-1].strftime('%d-%m-%Y')}. Hence, the date of loss "
                    + ("falls within the policy period." if _per[0] <= d_loss <= _per[-1] else
                       "does not fall within the stated policy period; applicability requires confirmation."))
        if ("date_of_loss" in chronology_discrepancies or
                re.search(r"FACT_CONFLICT:\s*date of loss\b", str(raw.get("_fact_conflicts") or ""), re.I)):
            validity = (f"The date of loss on the case record is {_ds}. The policy period is "
                        f"{_per[0].strftime('%d-%m-%Y')} to {_per[-1].strftime('%d-%m-%Y')}. "
                        + ("The recorded date falls within that period." if _per[0] <= d_loss <= _per[-1]
                           else "The recorded date falls outside that period; policy validity requires confirmation."))
        # The COMMON identity decision (repo_fill.apply_policy_identity): a
        # different policy reference or period in the evidence is stated, and
        # a loss outside the supplied policy's period is then UNRESOLVED --
        # never "valid", never "not valid".
        _id = _fire_json(raw, "_policy_identity")
        _id = _id if isinstance(_id, dict) else {}
        _refs = [r for r in _id.get("references") or [] if isinstance(r, dict) and r.get("policy_no")]
        _ref_txt = " ".join(f"{_client_doc_refers(r.get('doc_type'))} to Policy No. "
                            f"{r['policy_no']}." for r in _refs)
        _pno = pno or str(_id.get("policy_no") or "")
        # API display precedence: the PERIOD OF INSURANCE row shows the case record's
        # period; a schedule that states another one is the policy evidence, so both
        # are stated and nothing is concluded beyond what both support (a saved
        # identity from the older rule carries the API value as replaced_period)
        _doc_per = _dates_in(_id.get("document_period") or (
            " to ".join(_id.get("period") or []) if str(_id.get("replaced_period") or "").strip() else ""))
        _two = len(_doc_per) >= 2 and (_doc_per[0], _doc_per[-1]) != (_per[0], _per[-1])
        if _two:
            _in_api = _per[0] <= d_loss <= _per[-1]
            _in_doc = _doc_per[0] <= d_loss <= _doc_per[-1]
            _fp = lambda p: f"{p[0].strftime('%d-%m-%Y')} to {p[-1].strftime('%d-%m-%Y')}"
            validity = (f"The subject incident of loss occurred on {_ds}. The case record states the "
                        f"period of insurance as {_fp(_per)}, while the policy schedule supplied"
                        f"{(' (Policy No. ' + _pno + ')') if _pno else ''} states it as {_fp(_doc_per)}. "
                        + ("The date of loss falls within both periods; the period of insurance itself "
                           "requires confirmation." + (" " + _ref_txt if _ref_txt else "")
                           if _in_api and _in_doc else
                           (f"The date of loss falls within the period stated by the "
                            f"{'case record' if _in_api else 'policy schedule'} only. "
                            if _in_api or _in_doc else "The date of loss falls within neither period. ")
                           + (_ref_txt + " " if _ref_txt else "")
                           + "The validity of the policy as on the date of loss therefore cannot be "
                             "established from the documents supplied; a copy of the policy in force "
                             "on the date of loss"
                           + (" (" + ", ".join("Policy No. " + r["policy_no"] for r in _refs) + ")"
                              if _refs else "")
                           + " is required."))
        elif _id.get("validity") == "unresolved":
            validity = (f"The subject incident of loss occurred on {_ds}, while the policy "
                        f"supplied{(' (Policy No. ' + _pno + ')') if _pno else ''} shows the "
                        f"period of insurance from {_per[0].strftime('%d-%m-%Y')} to "
                        f"{_per[-1].strftime('%d-%m-%Y')}. Hence, the date of loss does not fall "
                        f"within the period of the policy supplied. "
                        + (_ref_txt + " " if _ref_txt else "")
                        + (f"The claim registration records a different period "
                           f"({_gc(_id.get('replaced_period')).strip()}). "
                           if str(_id.get("replaced_period") or "").strip() else "")
                        + "The validity of the policy as on the date of loss therefore cannot be "
                          "established from the documents supplied; a copy of the policy in force "
                          "on the date of loss"
                        + (" (" + ", ".join("Policy No. " + r["policy_no"] for r in _refs) + ")"
                           if _refs else "")
                        + " is required.")
        elif _refs and _per[0] <= d_loss <= _per[-1]:
            validity += " However, " + _ref_txt[0].lower() + _ref_txt[1:] + \
                " The policy reference is subject to confirmation."
    rec("Purview: Policy Validity", validity, source="DETERMINISTIC" if validity != FIRE_USER_FILL else "",
        doc="date of loss vs policy period (_policy_identity: schedule period, policy references)"
            + (" + time of loss" if raw.get("fire_time_of_loss") else ""),
        kind="deterministic" if validity != FIRE_USER_FILL else "")
    risk = _fire_addr(raw.get("fire_risk_location"))
    _risk_reference = bool(risk and re.search(
        r"^\s*(?:as\s+per|refer\s+(?:to\s+)?|see)\s+(?:the\s+)?(?:attached\s+)?(?:annexure|schedule)\b|"
        r"\blocations?\b[^.]*\bannexure|\btotal\s+\d+\s+(?:no\.?\s*(?:of\s+)?)?locations?\b", risk, re.I))
    if _risk_reference:
        risk = ""        # a statement of the schedule's locations, never an address to match

    # the place of loss is a DOCUMENT's reading (repo), or the case record's value that
    # a claim document's own reading of the incident site agrees with
    # (by its provenance: the Builder is handed the place of loss as fire_loss_location
    # whatever its source, so the key name alone proves nothing)
    _place_doc = str((prov.get(k_place) or {}).get("source") or "").startswith("repo:")
    _place_corroborated = _place_doc or any(location_match(place, str(r["value"]))[0] for r in inc_locs)
    # Both readings of the place are stated plainly (never which document says which: the
    # sources stay in the provenance and the conflict record) and the match is left open.
    _also = lambda rows: " and ".join("“%s”" % _fire_addr(r["value"]) for r in rows)
    if risk and place and _place_disagree:
        place_txt = (f"The risk location was printed in the policy schedule as “{risk}”. The place of "
                     f"loss was intimated as “{_place_api}”, while the incident is reported at "
                     f"“{place}”. Whether the loss occurred at the insured risk location "
                     f"requires confirmation.")
    elif risk and place and inc_other:
        # the documents place the incident elsewhere: both readings are stated, the
        # match is not concluded either way
        place_txt = (f"The risk location was printed in the policy schedule as “{risk}”. The place of "
                     f"loss is recorded as “{place}”, while the incident is also reported at "
                     + _also(inc_other)
                     + ". Whether the loss occurred at the insured risk location requires confirmation.")
    elif risk and place and location_match(risk, place)[0] and not _place_corroborated:
        # the case record repeats the policy's address: that is not a record of where
        # the incident happened
        place_txt = (f"The risk location was printed in the policy schedule as “{risk}”. The place of "
                     f"loss was intimated at the same address; the site of the incident is not "
                     f"separately recorded and requires confirmation.")
    elif risk and place:
        # FIRE-1 real-document correction: a structured EVIDENCE comparison (evidence_normalize.
        # compare_locations over premises / number / locality / PIN, with every other reading of
        # the same premises): 'matches' only for a MATCH; a PIN / number that differs anywhere is
        # stated and left open; a less specific reading 'corresponds'. No coverage decision.
        from backend.rag.evidence_normalize import compare_locations, MATCH, PARTIAL, MATERIAL
        _cmp = compare_locations(risk, place, [str(r.get("value") or "") for r in inc_locs])
        if _cmp["status"] == MATCH:
            place_txt = (f"The risk location was printed in the policy schedules as “{risk}” which "
                         f"matches with the loss location “{place}”.")
        elif _cmp["status"] == PARTIAL:
            place_txt = (f"The risk location was printed in the policy schedules as “{risk}”. The loss "
                         f"location is recorded as “{place}”, which corresponds to it in the particulars "
                         f"stated; the complete address requires confirmation.")
        elif _cmp["status"] == MATERIAL and location_match(risk, place)[0]:
            place_txt = (f"The risk location was printed in the policy schedules as “{risk}”. The loss "
                         f"location is recorded as “{place}”. The readings of the premises differ "
                         f"({'; '.join(_cmp['reasons'])}); whether the loss occurred at the insured risk "
                         f"location requires confirmation.")
        else:
            same = location_match(risk, place)[0]
            place_txt = (f"The risk location was printed in the policy schedules as “{risk}” which "
                         f"{'matches' if same else 'does not match'} with the loss location “{place}”.")
    elif place and _risk_reference:
        place_txt = (f"The policy schedule refers to an annexure for the insured risk locations. Whether "
                     f"the place of loss, “{place}”, is one of them requires confirmation from that annexure.")
    elif place and (_loc.get("text") or _loc.get("area_clause")):
        # the schedule describes its locations instead of printing an address (a number of
        # locations in an annexure, an area clause): stated as printed, never matched
        place_txt = ("The policy schedule records: "
                     + " ".join("“%s”" % x for x in (_loc.get("text"), _loc.get("area_clause")) if x)
                     + (f" The place of loss is recorded as “{place}”, while the incident is also "
                        f"reported at {_also(inc_other)}."
                        if inc_other else f" The loss location is “{place}”.")
                     + " Whether the place of loss is one of the insured locations requires confirmation "
                       "against the location details of the policy.")
    elif place:
        place_txt = (f"The risk location was not found in the policy document. The loss "
                     f"location is “{place}”.")
    else:
        place_txt = FIRE_USER_FILL
    if _place_disagree and not risk:
        place_txt += (f" The place of loss was intimated as “{_place_api}”; the place "
                      f"of loss requires confirmation.")
    if survey_loc and place:
        place_txt += (f" The survey of the affected property was carried out at "
                      f"“{survey_loc}”, which is not the place of loss.")
    rec("Purview: Place (Risk Location)", place_txt, source="DETERMINISTIC" if place else "",
        doc="loc_match(policy risk location, loss location)", kind="deterministic" if place else "")
    cat = str(pm.get("insured_category") or "").strip()
    items = _brief(str(pm.get("damaged_items") or "").strip())
    verdict = str(pm.get("comes_under_definition") or "").strip().lower()
    excluded = str(pm.get("excluded_items") or "").strip()
    defs = [d for d in (_fire_json(raw, "fire_property_definitions") or []) if isinstance(d, dict)]
    _def = next((d for d in defs if _norm_item_text(d.get("name")) == _norm_item_text(cat)), None) \
        or next((d for d in defs if _norm_item_text(d.get("name")) and
                 _norm_item_text(d.get("name")) in _norm_item_text(cat)), None)
    prop_src = ("LLM+DETERMINISTIC", "fire_semantic.property_match + policy definition",
                "llm_match+deterministic_template")
    if _sched:
        _loc_ref = _sched["location_reference"]
        prop_txt = (f"The claim has been lodged for {items or affected_names}. " if (items or affected_names) else "") + (
            f"The policy schedule records the {_sched['section']} Sum Insured of the insured locations, as "
            f"detailed under Policy Particulars; the Sum Insured applicable to the affected property "
            f"requires confirmation" + (" from the location annexure to the policy." if _loc_ref else "."))
        prop_src = ("POLICY+DETERMINISTIC", "the schedule's section entries (policy_particulars); the affected "
                    "location's own sum insured unresolved", "deterministic_template")
    elif covered:
        # The item the policy lists individually AND the claim names: the
        # common covered + affected property, in the policy's own words.
        many = len(covered) > 1
        _amts = [fmt_money(r.get("amount")) for r in covered if re.search(r"\d", str(r.get("amount") or ""))]
        _joined = (", ".join(covered_lbl[:-1]) + " and " + covered_lbl[-1]) if many else covered_lbl[0]
        prop_txt = (f"The affected item{'s' if many else ''}, {_joined}, "
                    f"{'are' if many else 'is'} individually listed as "
                    f"{'insured items' if many else 'an insured item'} in the policy"
                    + (f" (Sum Insured {' and '.join(_amts)})" if len(_amts) == len(covered) else "")
                    + f". Hence, the affected item{'s are' if many else ' is'} covered "
                      f"property under the policy.")
        prop_src = ("POLICY+DETERMINISTIC",
                    "policy insured-item list matched to the claim documents by identifier ("
                    + ", ".join(sorted({d for r in covered for d in r.get("matched_in") or []})) + ")",
                    "llm_extraction+deterministic_match")
    elif cat and items and verdict in ("yes", "no"):
        from backend.rag.fire_coverage import preliminary_text
        _property_names = [re.split(r"\s+[—–-]\s+|\s*\(", re.sub(r"^\s*[•◦➤\-*]\s*", "", ln))[0].strip()
                           for ln in _blines] or [x.strip() for x in (items or affected_names).split(",") if x.strip()]
        prop_txt = preliminary_text(raw, _property_names, si_rows or prim_items)
        prop_src = ("POLICY+DETERMINISTIC", "per-item potential schedule allocation; definition verdict "
                    "is not an exclusion or an admissibility decision", "deterministic_template")
    elif si_rows and (items or affected_names) and loc_conflict:
        # the documents place the incident elsewhere than the recorded place of loss:
        # the schedule's cover is stated, its response to THIS loss is not concluded
        _what = items or affected_names
        _secs = [f"‘{_fire_label(r.get('description'))}’ (Sum Insured {fmt_money(r.get('amount'))})"
                 for r, c in zip(si_rows, counted) if c and _gc(r.get("description")).strip()]
        prop_txt = (f"The claim has been lodged for {_what}. The policy schedule records "
                    + " and ".join(_secs) + " at the insured risk location. As the incident is reported at a location other than "
                    "the place of loss intimated, "
                    "whether this cover responds to the loss, and whether the claimed property comes "
                    "within its definition and terms, requires confirmation.")
        prop_src = ("POLICY+DETERMINISTIC", "applicable sum insured rows (si_decision) + affected "
                    "items; incident-site conflict (_incident_locations)", "deterministic_template")
    elif si_rows and (items or affected_names):
        # Selected SI rows can describe the whole scheduled risk. Their presence
        # does not establish that every property category responds to this loss.
        # Keep the SI table intact; allocate only the actual damaged property.
        from backend.rag.fire_coverage import preliminary_text
        _what = items or affected_names
        _names = [str(r.get("item") or "").strip() for r in aff_rows if str(r.get("item") or "").strip()]
        _names = _names or [x.strip() for x in _what.split(",") if x.strip()]
        _secs = [f"‘{_fire_label(r.get('description'))}’ (Sum Insured {fmt_money(r.get('amount'))})"
                 for r, c in zip(si_rows, counted) if c and _gc(r.get("description")).strip()]
        prop_txt = (f"The claim has been lodged for {_what}. The policy schedule lists "
                    + " and ".join(_secs) + ". These scheduled entries do not establish that "
                    "all of these property sections apply to this loss. "
                    + preliminary_text(raw, _names, si_rows, label_formatter=_fire_label))
        prop_src = ("POLICY+DETERMINISTIC", "per-item potential schedule allocation; selected SI "
                    "rows alone do not establish property applicability", "deterministic_template")
    elif prim_items and (_blines or items):
        # No applicable row, no definition verdict -- but the policy schedule's own
        # items are known (policy_particulars). Affected property is related to an
        # item only through a word of its own name that one schedule item alone
        # prints; everything else is left for allocation. Never a coverage verdict.
        _names = [re.split(r"\s+[—–-]\s+|\s*\(", re.sub(r"^\s*[•◦➤\-*]\s*", "", ln))[0].strip()
                  for ln in _blines] or [x.strip() for x in items.split(",")]
        _match, _unm = _ppm.match_items(prim_items, _names)
        _amt = {r["description"]: fmt_money(r.get("amount")) for r in prim_items}
        prop_txt = (f"The policy schedule lists {len(prim_items)} insured item"
                    f"{'' if len(prim_items) == 1 else 's'} (set out under Policy Particulars)"
                    + (f", with a total Sum Insured of {pol_total_txt}" if pol_total_txt else "") + ".")
        if _match:
            prop_txt += (" Of the affected property recorded during the survey, "
                         + "; ".join(f"{', '.join(v)} relate"
                                     f"{'s' if len(v) == 1 else ''} to the item ‘{_gc(k)}’ "
                                     f"({_amt.get(k, '')})" for k, v in _match.items()) + ".")
        if _unm:
            prop_txt += (" The remaining affected property (" + ", ".join(_unm[:12])
                         + (", etc." if len(_unm) > 12 else "") + ") could not be related to a "
                         "specific item of the schedule from the documents available.")
        for r in related:
            for ov in r.get("overlap") or []:
                prop_txt += (f" A separate policy (No. {r['policy_no']}) also covers "
                             f"‘{_gc(ov.get('primary_item'))}’: possible "
                             f"concurrent cover, subject to confirmation.")
        prop_txt += (" The allocation of the damaged property to the items of the policy "
                     "schedule, and whether it falls within the definition and terms of the "
                     "cover, are subject to verification of the policy wording and of the "
                     "documents to be submitted by the insured.")
        prop_src = ("POLICY+DETERMINISTIC", "policy schedule items (policy_particulars) matched "
                    "to the affected items on words of their own names", "deterministic_template")
    elif si_total_only and (items or affected_names):
        # the schedule states a total only: the cover of the affected property and its
        # Sum Insured are questions, never answered from the aggregate
        prop_txt = (f"The claim has been lodged for {items or affected_names}. The policy schedule states a "
                    f"total Sum Insured of {pol_total_txt}"
                    + (f" for the {_loc['count']} locations covered under the policy" if _loc.get("count") else "")
                    + " and does not list the insured property individually. Whether the affected property "
                      "is insured property at the place of loss, and the Sum Insured applicable to it, "
                      "require confirmation.")
        prop_src = ("POLICY+DETERMINISTIC", "the policy's printed total and location statement "
                    "(policy_particulars)", "deterministic_template")
    elif si_recorded and (items or affected_names):
        # The policy's values are known, which of them responds is not: say so,
        # never a red placeholder beside source-supported values.
        # (body prose never repeats a section LABEL: a wrapped line that starts with
        # it is read back by the artifact audit as that section)
        prop_txt = (f"The claim has been lodged for {items or affected_names}. The policy records "
                    f"the covers listed in the table above; which of them responds to this "
                    f"loss, and whether the claimed property comes within its definition and "
                    f"terms, requires confirmation.")
        prop_src = ("POLICY+DETERMINISTIC", "recorded sum insured values; applicability "
                    "unresolved (_policy_selection)", "deterministic_template")
    else:
        prop_txt = FIRE_USER_FILL
    if loc_conflict and prop_txt != FIRE_USER_FILL and (covered or (cat and items and verdict in ("yes", "no"))):
        prop_txt += (" As the incident is reported at a location other than the place of loss intimated, "
                     "this is subject to confirmation of where the loss occurred.")
    # Classes of property the SCHEDULE removes from cover (policy_particulars.
    # scope_restrictions): stated as printed beside the property question -- never a
    # conclusion that the affected property falls within one, never ignored.
    _scope = [s for s in prim.get("scope_restrictions") or [] if isinstance(s, dict) and s.get("text")]
    if _scope and prop_txt != FIRE_USER_FILL:
        prop_txt += (" The policy schedule further records: "
                     + " ".join("“%s”" % _gc(s["text"]).rstrip(".") + "." for s in _scope)
                     + " Whether the affected property, or any part of the damage described in the claim "
                       "documents, falls within " + ("this provision" if len(_scope) == 1 else "these provisions")
                     + " requires confirmation from the policy's definitions and the insured's asset records; "
                       "it is not concluded here that " + ("it applies" if len(_scope) == 1 else "they apply")
                     + " to the affected property.")
        rec("Purview: schedule scope restrictions", "; ".join(s["text"] for s in _scope), source="POLICY",
            doc=str(prim.get("source_document") or ""), kind="deterministic",
            evidence="pages " + ", ".join(str(s.get("page")) for s in _scope))
    _has = prop_txt != FIRE_USER_FILL
    rec("Purview: Property (Item Covered)", prop_txt, source=prop_src[0] if _has else "",
        doc=prop_src[1] if _has else "", kind=prop_src[2] if _has else "")
    use = str(sem.get("actual_premises_use") or "").strip()
    conf = str(sem.get("occupancy_conforms") or "").strip().lower()
    from backend.rag.fire_ila_quality import verified_survey as _fire_verified_survey
    occ_inline = " ".join(str(occupancy or "").split())   # a printed line break is no sentence break
    if not occupancy and shop:
        # No occupancy in the policy: the occupancy is the business the
        # insured is engaged in, as the documents establish it (or as the
        # surveyor typed the type of shop).
        occ_txt = (f"The insured is engaged in "
                   f"{(not shop_edit and biz_evidence) or shop.lower() + ' activity'}. "
                   f"Accordingly, the risk "
                   f"occupancy is ‘{shop}’. The policy schedule does not print a separate "
                   f"occupancy for the risk.")
    elif not occupancy:
        occ_txt = FIRE_NOT_FOUND
    elif use and conf in ("yes", "no") and not loc_conflict and _fire_verified_survey(raw, chronology_discrepancies):
        occ_txt = (f"As per the policy, the type of premises/shop is described as ‘{occ_inline}’. "
                   f"On verification during the course of survey, we observed that the affected "
                   f"premises is {use}. Thus, the occupancy at the risk location is in "
                   + ("conformity" if conf == "yes" else "non-conformity")
                   + " with the occupancy mentioned in the policy.")
    elif use or biz_evidence:
        # The ACTUAL use is evidenced (the premises' use, else the insured's
        # business as the documents establish it) but conformity with the
        # policy occupancy is not: say so -- never conclude either way.
        occ_txt = (f"As per the policy, the type of premises/shop is described as ‘{occ_inline}’. "
                   + ("The affected premises is reported to be %s. "
                      % re.sub(r"^(?:is\s+)?being\s+", "", use, flags=re.I) if use else
                      f"The insured's business is reported as ‘{biz_evidence}’. ")
                   + "Conformity of this use with the occupancy mentioned in the policy is subject "
                     "to verification.")
    else:
        occ_txt = (f"As per the policy, the type of premises/shop is described as ‘{occ_inline}’. "
                   f"Actual use of the affected premises and its conformity with the policy "
                   f"occupancy: {FIRE_USER_FILL}.")
    rec("Purview: Risk Occupancy", occ_txt,
        source=("POLICY+LLM" if occupancy else "LLM" if shop else ""),
        doc="policy occupancy + fire_semantic.actual_premises_use / occupancy_conforms "
            "(else insured business evidence; conformity 'not established' when undetermined)"
            if occupancy else ("fire_semantic.insured_business_short"
                               if str(sem.get("insured_business_short") or "").strip()
                               else "about_the_insured") if shop else "",
        kind="deterministic_template+llm_judgement" if occupancy
        else "deterministic_template+llm_phrase" if shop else "")
    # INSURABLE INTEREST: only what the policy itself establishes (the insured named
    # on it, the interests its schedule lists); ownership of the affected property
    # is never asserted, and property the schedule describes as other people's
    # (customers' goods, goods in trust) is named as still to be confirmed.
    interest_txt = FIRE_USER_FILL
    _fins = [str(f).strip() for f in prim.get("financiers") or [] if str(f).strip()]
    if prim and (prim_items or pol_total_txt or _fins) and insured_name not in ("", FIRE_USER_FILL):
        _others = _ppm.items_held_for_others(prim_items)
        _ints = [_fire_label(r["description"]) for r in prim_items]
        interest_txt = (f"The policy stands in the name of {insured_name}"
                        + ((", and its schedule includes " + " and ".join(f"‘{x}’" for x in _ints)
                            + (" as insured interests" if len(_ints) > 1 else " as an insured interest"))
                           if _ints else "")
                        + "."
                        + ((" " + (", ".join(_fins[:-1]) + " and " + _fins[-1] if len(_fins) > 1 else _fins[0])
                            + (" are" if len(_fins) > 1 else " is")
                            + " named in the policy as the financial institution" + ("s" if len(_fins) > 1 else "")
                            + (", under the Agreed Bank Clause" if prim.get("bank_clause") else "")
                            + ".") if _fins else "")
                        + " The insured's insurable interest in the affected property remains "
                          "subject to verification of the relevant ownership and stock records "
                          "to be submitted by the insured.")
        if _others:
            interest_txt += (" For " + ", ".join(f"‘{_gc(o)}’" for o in _others)
                             + ", the basis on which the insured holds the property of others "
                               "and the related records are also to be confirmed.")
        interest_txt = deshout_segments(interest_txt)     # a financier printed in capitals
        rec("Purview: Insurable Interest", interest_txt, source="POLICY+DETERMINISTIC",
            doc="insured named on the policy + schedule items (policy_particulars); ownership "
                "never asserted", kind="deterministic_template")
    else:
        rec("Purview: Insurable Interest", FIRE_USER_FILL, source="STATIC", kind="static")
    # The claim documents name ANOTHER owner of the affected property (repo_fill's
    # interest finding): the report says the interest is open -- never that it
    # exists, never that it does not.
    _oth = re.search(r"the affected ([\w -]{2,40}?) as another party's",
                     str(raw.get("_insured_interest") or ""))
    if _oth:
        _sent = (f"The affected {_oth.group(1).strip()} is recorded as the "
                 f"property of another party; the insured's insurable interest in it, and the "
                 f"section of the policy that responds to this loss, require confirmation.")
        interest_txt = (_sent if interest_txt == FIRE_USER_FILL and insured_name in ("", FIRE_USER_FILL)
                        else (f"The policy stands in the name of {insured_name}. {_sent}"
                              if interest_txt == FIRE_USER_FILL else interest_txt + " " + _sent))
        rec("Purview: Insurable Interest", interest_txt, source="CLAIM DOCUMENT+DETERMINISTIC",
            doc="claim evidence naming another owner (_insured_interest); ownership never asserted",
            kind="deterministic_template")
    purview = [
        {"num": "i.", "title": "CAUSE OF LOSS", "paras": ppc or ["" if _cleared("fire_pp_cause") else FIRE_USER_FILL]},
        {"num": "ii.", "title": "POLICY VALIDITY",
         "paras": final("fire_pp_validity", validity, "Purview: Policy Validity")},
        {"num": "iii.", "title": "PLACE (RISK LOCATION)",
         "paras": final("fire_pp_place", place_txt, "Purview: Place (Risk Location)")},
        {"num": "iv.", "title": "PROPERTY (ITEM COVERED)",
         "paras": final("fire_pp_property", prop_txt, "Purview: Property (Item Covered)")},
        {"num": "v.", "title": "RISK OCCUPANCY",
         "paras": final("fire_pp_occupancy", occ_txt, "Purview: Risk Occupancy")},
        {"num": "vi.", "title": "INSURABLE INTEREST",
         "paras": final("fire_pp_interest", interest_txt, "Purview: Insurable Interest")},
    ]

    # ── Insured's claim / Provision / Status ────────────────────────────────
    nature_word = str(sem.get("loss_nature") or "").strip().lower()
    if not nature_word:
        _c = cause_brief.lower()
        nature_word = ("fire damage" if "fire" in _c else "theft" if re.search(r"theft|burglar", _c)
                       else "water damage" if re.search(r"wet|water|flood|rain", _c) else "damage")
    biz = re.sub(r"^the\s+", "", str(sem.get("insured_business_short") or "").strip(), flags=re.I)
    comp = [r for r in (_fire_json(raw, "fire_claimed_contents") or []) if isinstance(r, dict)]
    comp = [r for r in comp if str(r.get("description") or "").strip()]
    comp_total = sum(v for v in (_amount_value_of(r.get("amount")) for r in comp) if v) if comp else 0
    # INSURED'S CLAIM: ONE concise amount sentence. The estimate as intimated (the
    # case record's estimatedLoss), else a formal claim figure, each under its own
    # label; else the pending status. No item names, specifications, quantities,
    # rates or item-wise calculation: the Affected Items table is the inventory and
    # the claimed contents stay in the record for assessment.
    _towards = "towards the affected items mentioned above" if (aff_rows or affected) else "towards the loss"
    if estimate:
        claim_txt = f"The insured has intimated an estimated loss of {estimate} {_towards}."
        _cdoc = "template: estimatedLoss (case record)"
    elif re.search(r"\d", loss_bill or "") and loss_bill != _ARC:
        claim_txt = f"The insured has lodged a formal claim of {loss_bill} {_towards}."
        _cdoc = "template: formal claim (claim_bill_amount)"
    else:
        claim_txt = ("The amount of the insured's estimate or claim has not yet been established from "
                     "the documents on record.")
        _cdoc = "no estimate in the case record and no supported formal claim figure"
    rec("Insured's Claim", claim_txt, source="DETERMINISTIC", doc=_cdoc, kind="deterministic_template")
    if comp:
        rec("Insured's Claim: claimed contents (retained, not printed)", "; ".join(
            f"{r['description']}: {fmt_money(r.get('amount'))}" for r in comp), source="CLAIM DOCUMENT",
            doc="fire_claimed_contents (claim bill lines as extracted; see _claim_bill_check)",
            kind="presentation_excluded",
            evidence="lines total %s" % fmt_money(str(comp_total)) if comp_total else "")
    # PROVISION AMOUNT: the ONE standard AKG reserve sentence; its only variable is the
    # surveyor's reserve (the Builder's Provision Amount, else the red slot). Never
    # computed, never the estimate or a Sum Insured: Claim Details and the policy
    # particulars state those, this section does not repeat them.
    prov_txt = FIRE_PROVISION_TEXT.format(amount=provision_amt or "Rs. " + _FIRE_SLOT)
    rec("Provision Amount paragraph", prov_txt, source="DETERMINISTIC",
        doc="standard AKG reserve wording + the surveyor's reserve (fire_provision_amount)",
        kind="deterministic_template")
    # STATUS: the ONE standard LOR sentence; its only variable is the LOR e-mail's
    # date (the API's lorDate, or the date the surveyor enters in the Builder's LOR
    # Date field) -- none on record -> the red slot, completed before a FINAL issue,
    # never an invented date. No other status sentence is added. The documents the
    # case records as collected / requested stay in their own fields; evidence that
    # contradicts the standard wording is named for review (_fire_status_findings).
    k_lor = _first("lor_date")
    _lor = _fire_date(raw.get(k_lor)) if k_lor and _parse_dmy(raw.get(k_lor)) else ""
    status = FIRE_LOR_STATUS.format(date=_lor or _FIRE_SLOT)
    if _lor:
        rec("Status", status, k_lor)
    else:
        rec("Status", status, source="missing",
            doc="standard LOR wording; the LOR e-mail date is not on record (Report Builder: LOR Date)",
            kind="user_fill")

    # No genuine statement on record -> no section (never an empty Quote / Unquote).
    # One block per maker: their voices and accounts are never combined.
    _statement_titles = list(dict.fromkeys(b.get("title") or "Written Statement" for b in stmt_blocks))
    stmt_section = ({"key": "eyewitness", "title": (_statement_titles[0].upper() if len(_statement_titles)==1 else "STATEMENTS ON RECORD"), "kind": "statement",
                     "blocks": stmt_blocks,
                     # the first block, as the earlier model read it
                     "intro": " ".join(stmt_blocks[0]["intro"]), "quote": stmt_blocks[0]["quote"]}
                    if stmt_blocks else None)
    sections = [
        {"key": "claim_details", "title": "CLAIM DETAILS", "kind": "table",
         "rows": [{"label": a, "value": b} for a, b in claim_rows]},
        {"key": "policy_particulars", "title": "POLICY PARTICULARS", "kind": "table",
         "intro": _FIRE_PP_INTRO, "rows": pol_rows},
        {"key": "preamble", "title": "PREAMBLE", "kind": "paras", "paras": preamble},
        {"key": "about", "title": "ABOUT THE INSURED", "kind": "paras",
         "paras": about or ["" if _cleared("about_the_insured") else FIRE_USER_FILL]},
        # blank -> one empty line under the heading (editable in Word), never a placeholder
        {"key": "construction", "title": _FSn.TITLES[_FSn.CONSTRUCTION_KEY], "kind": "paras",
         "paras": construction or [""]},
        {"key": "circumstances", "title": "CIRCUMSTANCES OF LOSS", "kind": "paras",
         "paras": circ or ["" if _cleared("fire_circumstances") else FIRE_USER_FILL]},
        stmt_section,
        {"key": "newspaper_police", "title": _FSn.TITLES[_FSn.NEWS_KEY], "kind": "paras",
         "paras": news_police or [""]},
        {"key": "nature", "title": ("NATURE & EXTENT OF LOSS" if lkind == NON_PHYSICAL_LOSS
                                    else "NATURE & EXTENT OF DAMAGE"), "kind": "paras",
         "paras": [" ".join(nature)] if nature else ["" if _cleared("fire_nature_extent") else FIRE_USER_FILL]},
        ({"key": "observations", "title": "OBSERVATIONS & FINDINGS", "kind": "paras",
          "paras": [_obs_typed], "verbatim": True} if _obs_typed else
         {"key": "observations", "title": "OBSERVATIONS & FINDINGS", "kind": "bullets",
          "items": obs, "numbered": True, "groups": [list(g) for g in _obs_groups]} if obs else
         {"key": "observations", "title": "OBSERVATIONS & FINDINGS", "kind": "paras",
          "paras": ["" if _cleared("fire_observations_final") else FIRE_USER_FILL]}),
        {"key": "purview", "title": "POLICY PURVIEW", "kind": "subsections",
         "subsections": purview},
        {"key": "insured_claim", "title": "INSURED’S CLAIM", "kind": "paras",
         "paras": final("fire_insured_claim", claim_txt, "Insured's Claim")},
        {"key": "provision", "title": "PROVISION AMOUNT", "kind": "paras",
         "paras": final("fire_provision_text", prov_txt, "Provision Amount paragraph")},
        {"key": "status", "title": "STATUS", "kind": "paras",
         "paras": final("fire_status", status, "Status")},
    ]
    # THE ONE section order (FIRE_SECTION_ORDER): both renderers print the model in this order and
    # the Report Builder's sections mirror it (frontend schema.fire_field_sections)
    sections = sorted((s for s in sections if s), key=lambda s: FIRE_SECTION_ORDER.index(s["key"]))
    if aff_rows:
        # AFFECTED ITEMS prints as its own FULL-WIDTH table (the renderers end the
        # two-column table there); the text value stays the row's plain form.
        for r in sections[0]["rows"]:
            if r["label"] == "AFFECTED ITEMS":
                # a condition the claim list RECORDS is not our observation: the
                # column says what it is (the surveyor's own table keeps its header)
                r["items_table"] = _AI.table(aff_rows, normalize_count_units=True, headers=(
                    {"condition": _AI.RECORDED_CONDITION_HEADER}
                    if src_rows and not rows_edit else None))
    sections = _fire_builder_structure([s for s in sections if s], raw, report or {})
    # the DECLARATION closes the body, after every Builder-added section: static AKG
    # wording, outside every Builder section (no edit, hide or removal reaches it)
    sections.append({"key": "declaration", "title": FIRE_DECLARATION_TITLE, "kind": "paras",
                     "paras": list(FIRE_DECLARATION), "static": True})
    rec("Declaration", "\n\n".join(FIRE_DECLARATION), source="STATIC", doc="fixed AKG declaration",
        kind="static")
    # Fire-only drafting safeguards operate on the composed copy. Preserve
    # Builder edits, deliberate blanks, quotations and policy wording.
    from backend.rag import fire_ila_quality as _FIQ
    _quality_keys = {"preamble": "fire_preamble", "about": "about_the_insured",
                     "construction": "fire_construction", "newspaper_police": "fire_newspaper_police_report",
                     "circumstances": "fire_circumstances", "nature": "fire_nature_extent",
                     "observations": "fire_observations_final", "provision": "fire_provision_text",
                     "status": "fire_status", "insured_claim": "fire_insured_claim"}
    _protected = {section for section, key in _quality_keys.items()
                  if _typed(key) or (key in FIRE_DERIVED_KEYS and (edited(key) or _cleared(key)))}
    if _typed("fire_observations"):
        _protected.add("observations")
    # A manual policy subsection protects itself, never its untouched peers.
    _protected.update(k for k in _FIRE_KEY_PURVIEW if _typed(k) or edited(k) or _cleared(k))
    sections, _drafting_changes = _FIQ.prepare(sections, raw, _protected, chronology_discrepancies)
    _prior_sections = {s.get("key"): s for s in sections}
    sections, _intelligence_findings = _FII.report_sections(sections, raw, _protected,
        context={"appointment": appoint_mail or appoint_rec,
                 "verified_survey": _FIQ.verified_survey(raw, chronology_discrepancies)})
    # Qualifying one uncertain attendance must not erase other independently
    # established visits. Preserve their attribution even when the automatic
    # preamble was replaced by a drafting safeguard. Manual prose stays exact.
    if "preamble" not in _protected:
        for _section in sections:
            if _section.get("key") != "preamble":
                continue
            _printed_dates = set(_fire_date_list(" ".join(_section.get("paras") or [])))
            _missing_visits = []
            for _visit in _fire_supported_attendances(raw):
                _dates = {tuple(d) for d in _visit["dates"]}
                if not _dates <= {(d.year, d.month, d.day) for d in _printed_dates}:
                    _missing_visits.append(_visit.get("display") or _fire_dates(_visit.get("dates_text")))
            if _missing_visits:
                _section.setdefault("paras", []).append(
                    "The inspection records separately record attendance on %s." %
                    "; ".join(dict.fromkeys(_missing_visits)))
    _drafting_changes = list(set(_drafting_changes) | {s.get("key") for s in sections
                              if s != _prior_sections.get(s.get("key"))})
    for _section in sections:
        _sk = _section.get("key")
        if _sk in _drafting_changes:
            _text = "\n\n".join(_section.get("paras") or _section.get("items") or [])
            if _quality_keys.get(_sk):
                V[_quality_keys[_sk]] = _text
            rec("Evidence-qualified drafting: " + _sk, _text, source="DETERMINISTIC",
                doc="retained source evidence and automatic prose only", kind="drafting_safeguard")
    # Policy qualifications change nested paragraphs, not the parent section's
    # text. Hand the Builder the final composed subsection, including manual
    # wording already protected above, rather than the pre-qualification draft.
    # Use stable subsection identity: deleted fields compact the printed list.
    _purview_keys = [k for k in _FIRE_KEY_PURVIEW if k not in {
        key for keys in ((report or {}).get("deleted_fields") or {}).values()
        for key in (keys or [])}]
    for _section in sections:
        if _section.get("key") == "purview":
            for _key, _subsection in zip(_purview_keys, _section.get("subsections") or []):
                V[_key] = "\n\n".join(_subsection.get("paras") or [])
    # the cross-section consistency check over the report AS COMPOSED (fire_evidence):
    # surveyor findings, never a change to what prints -- plus the two invariants only the
    # composer can see: the case record's display values and the statement's quotation
    try:
        from backend.rag import fire_evidence as _FE
        _fnd = _FE.check(sections, aff_rows, raw, table_edited=bool(aff_edit))
        _fnd += _FIQ.findings(sections, aff_rows, raw, chronology_discrepancies, _protected)
        _fnd += _intelligence_findings
        # the section-writing contract: approved static wording present; points held
        _fnd += _FIC.static_findings(sections, _protected)
        _fnd += _FIC.observation_finding(_obs_held)
        _fnd += _fire_later_survey_readings(raw)
        _fnd += _fire_api_display_findings(sections, page1, raw, prov) + _quote_findings
        # construction readings that disagree; a media / police record dating the incident off
        # the date of loss (fire_sections): reviewed, never resolved
        _fnd += _FSn.findings(raw)
        _fnd += _fire_photo_findings((report or {}).get("photo_paths"))
        _fnd += _fire_claim_status_findings(raw, prov, sections, estimate=bool(estimate),
                                            bill_shown=bool(_bill_figure and not estimate),
                                            status_edited=bool(edited("fire_status")))
        # the report reads in English (fire_evidence.language_check): what prints, what the
        # English backstop dropped from a value it prints, and the source-list rows against
        # their own source reading -- named for the release review, never rewritten
        _fnd += _FE.language_check(sections, page1, _AI.rows_from_source(src_rows) if src_rows else [],
                                   _fire_language_sources(raw, report, bool(obs_edit), bool(rows_edit),
                                                          bool(aff_edit), bool(src_rows), ex_rows, si_rows),
                                   _fire_language_records(raw),
                                   withheld=_fire_json(raw, "_untranslated_item_rows") or [])
        V[_FE.FINDINGS_KEY] = json.dumps(_fnd, ensure_ascii=False)
    except Exception as _ce:
        log.warning("fire consistency check skipped: %s", _ce)
        # A failed validator is not a completed check. Keep drafts available,
        # but route this failure into the existing final-release review gate.
        V["_narrative_consistency"] = json.dumps([{
            "code": "FIRE_ILA_VALIDATION_INCOMPLETE", "section": "report",
            "severity": "major", "category": "Validation incomplete",
            "detail": "The Fire ILA consistency validation did not complete.",
            "text": "", "values": [], "evidence": [],
            "action": "Restore and rerun validation before final issue; a draft may be reviewed."}])
    V.update(fire_loss_location=place, fire_survey_location=survey_loc, fire_risk_location=risk)
    return {"profile": "fire_ila", "page1": page1, "sections": sections,
            "values": V, "provenance": P, "source_map": [
                {"value": a, "source_class": b, "rule": c} for a, b, c in FIRE_SOURCE_MAP]}


# ── Fire ILA: what the report-language check reads ───────────────────────────
# The values the Fire composer prints THROUGH the English backstop (_gc): what the
# backstop drops from one of them is named (fire_evidence.language_check), never lost
# silently. (key, finding section, the field as printed). A derived key untouched by the
# surveyor holds the composed English the Builder was handed, so it names nothing.
_FIRE_LANG_SOURCES = (
    ("about_the_insured", "about the insured", "ABOUT THE INSURED"),
    ("fire_construction", "construction", "CONSTRUCTION"),
    ("fire_circumstances", "circumstances", "CIRCUMSTANCES OF LOSS"),
    ("fire_newspaper_police_report", "newspaper / police", "NEWSPAPER CUTTING / POLICE REPORT"),
    ("fire_nature_extent", "nature", "NATURE & EXTENT OF DAMAGE"),
    ("fire_observations", "observations", "OBSERVATIONS & FINDINGS"),
    ("fire_observations_final", "observations", "OBSERVATIONS & FINDINGS"),
    ("fire_pp_cause", "cause", "POLICY PURVIEW - CAUSE OF LOSS"),
    ("fire_pp_validity", "purview", "POLICY PURVIEW - POLICY VALIDITY"),
    ("fire_pp_place", "purview", "POLICY PURVIEW - PLACE / RISK LOCATION"),
    ("fire_pp_property", "purview", "POLICY PURVIEW - PROPERTY"),
    ("fire_pp_occupancy", "purview", "POLICY PURVIEW - OCCUPANCY"),
    ("fire_pp_interest", "purview", "POLICY PURVIEW - INSURABLE INTEREST"),
    ("fire_preamble", "preamble", "PREAMBLE"),
    ("fire_insured_claim", "insured's claim", "INSURED'S CLAIM"),
    ("fire_provision_text", "provision", "PROVISION AMOUNT"),
    ("fire_status", "status", "STATUS"),
    ("fire_type_of_shop", "policy particulars", "TYPE OF SHOP"),
    ("cause_of_loss_brief", "claim details", "CAUSE OF LOSS"),
)


def _fire_language_sources(raw: dict, report: dict, obs_edited: bool, rows_edited: bool,
                           text_edited: bool, source_rows: bool, ex_rows: list, si_rows: list) -> list:
    """[(section, field, raw value | the pieces already dropped)] the composer printed through
    the English backstop: each value as it stands, plus what the formatting pass (_fire_fmt)
    dropped from it before composition."""
    gone = _fire_json(raw, FIRE_LANG_REMOVED_KEY)
    gone = gone if isinstance(gone, dict) else {}
    keys = [(k, sec, lbl) for k, sec, lbl in _FIRE_LANG_SOURCES
            if not (k == "fire_observations" and obs_edited)]
    if text_edited and not rows_edited:
        keys.append(("fire_affected_items", "claim details", "AFFECTED ITEMS"))
    elif not text_edited and not source_rows:
        keys += [(k, "claim details", "AFFECTED ITEMS") for k in ("affected_item_name", "affected_items_specification")]
    keys += [(k, "statement", "STATEMENT OF EYEWITNESS (introduction)")
             for k in sorted(set(raw) | set(gone)) if str(k).startswith("fire_eyewitness_intro")]
    out = []
    for k, sec, lbl in keys:
        if raw.get(k):
            out.append((sec, lbl, raw.get(k)))
        if isinstance(gone.get(k), dict) and isinstance(gone[k].get("pieces"), list):
            out.append((sec, lbl, gone[k]["pieces"]))
    out += [("policy particulars", "EXCESS", r.get("text")) for r in ex_rows or [] if isinstance(r, dict)]
    out += [("policy particulars", "SUM INSURED", r.get("description")) for r in si_rows or [] if isinstance(r, dict)]
    for items in ((report or {}).get("custom_fields") or {}).values():
        out += [("custom", str(c.get("label") or "ADDITIONAL DETAIL"), c.get("value"))
                for c in items or [] if isinstance(c, dict)]
    for cs in (report or {}).get("custom_sections") or []:
        if isinstance(cs, dict):
            out += [("custom", "%s - %s" % (cs.get("name") or "", r.get("label") or ""), r.get("value"))
                    for r in cs.get("rows") or [] if isinstance(r, dict)]
    return out


def _fire_language_records(raw: dict) -> list:
    """[(document, page, source text)]: the stored source readings a passage in another
    language is located in -- each affected-item source row's reading, each statement
    segment in its own language."""
    from backend.rag import statement_fidelity as _SF
    out = []
    for r in _fire_json(raw, "fire_item_rows_source") or []:
        if not isinstance(r, dict):
            continue
        try:
            o = json.loads(r.get("original") or "{}")
        except (TypeError, ValueError):
            o = {}
        text = str(r.get("source_text") or "") or " ".join(
            str(v) for v in (o.values() if isinstance(o, dict) else []) if isinstance(v, str))
        out.append((str(r.get("source_document") or ""), r.get("source_page"), text))
    for st in _SF.container(raw.get(_SF.STATEMENT_KEY))["statements"]:
        doc = str(st.get("source_document") or "")
        segs = [g for g in st.get("segments") or [] if isinstance(g, dict)]
        out += [(doc, g.get("page"), str(g.get("original") or "")) for g in segs]
        if not segs:
            pages = st.get("pages") if isinstance(st.get("pages"), list) else []
            out.append((doc, pages[0] if pages else None, str(st.get("transcription_original") or "")))
    return out


# ── Fire ILA: the Report Builder's structure edits ───────────────────────────
# SCREEN == REPORT for what the surveyor does to the Builder's STRUCTURE, not
# only its values: a renamed field prints under its new label, a removed field /
# a hidden section does not print, a field or section the surveyor added prints
# where they added it. The Fire composer used to ignore all four (the Engineering
# renderer honours them), so a Fire report silently dropped the surveyor's own
# rows. Builder key -> the model element that prints it.
_FIRE_KEY_ROW = {
    "date_of_loss": ("claim_details", "DATE OF LOSS"),
    "date_of_intimation": ("claim_details", "DATE OF INTIMATION TO US"),
    "date_of_survey": ("claim_details", "DATE OF SURVEY"),
    "fire_loss_location": ("claim_details", "PLACE OF LOSS"),
    "cause_of_loss_brief": ("claim_details", "CAUSE OF LOSS"),
    "fire_affected_items": ("claim_details", "AFFECTED ITEMS"),
    # LOSS CLAIMED is the case record's estimated loss; Claim Details closes with it
    # and the provision
    "md_intimated_loss": ("claim_details", "LOSS CLAIMED"),
    "fire_provision_amount": ("claim_details", "PROVISION AMOUNT"),
    "policy_no": ("policy_particulars", "POLICY TYPE & NO."),
    "policy_period": ("policy_particulars", "PERIOD OF INSURANCE"),
    "fire_type_of_shop": ("policy_particulars", "TYPE OF SHOP"),
    "fire_total_sum_insured": ("policy_particulars", "TOTAL SUM INSURED"),
    "fire_si_rows": ("policy_particulars", "SUM INSURED"),
    "fire_excess_rows": ("policy_particulars", "EXCESS"),
}
_FIRE_KEY_SECTION = {
    "fire_preamble": "preamble", "about_the_insured": "about",
    "fire_construction": "construction", "fire_newspaper_police_report": "newspaper_police",
    "fire_circumstances": "circumstances", "fire_eyewitness": "eyewitness",
    "fire_nature_extent": "nature", "fire_observations_final": "observations",
    "fire_insured_claim": "insured_claim", "fire_provision_text": "provision",
    "fire_status": "status",
}
_FIRE_KEY_PURVIEW = {"fire_pp_cause": 0, "fire_pp_validity": 1, "fire_pp_place": 2,
                     "fire_pp_property": 3, "fire_pp_occupancy": 4, "fire_pp_interest": 5}
# Builder section -> the model sections it edits (hide) and where an added field
# of it prints (after the last of them).
_FIRE_BUILDER_SECTIONS = {
    "1. CLAIM DETAILS": ("claim_details",),
    # the PREAMBLE follows the claim details (FIRE_SECTION_ORDER): its own Builder section,
    # shown on the Claim tab (a removed preamble field is honoured whichever section recorded it)
    "PREAMBLE": ("preamble",),
    "2. POLICY PARTICULARS": ("policy_particulars",),
    "3. REPORT NARRATIVE": ("about", "construction", "circumstances", "eyewitness", "newspaper_police",
                            "nature", "observations"),
    "4. POLICY PURVIEW": ("purview",),
    "5. FINAL DETAILS": ("insured_claim", "provision", "status"),
}
_ROMAN = ("i.", "ii.", "iii.", "iv.", "v.", "vi.", "vii.", "viii.", "ix.", "x.", "xi.", "xii.")


def _fire_builder_structure(sections: List[Dict[str, Any]], raw: dict,
                            report: dict) -> List[Dict[str, Any]]:
    """`sections` with the Builder's renames, removals, hidden sections and added
    fields / sections applied. Pure; a report with none of them is unchanged."""
    def lbl(k):
        return _gc(raw.get(f"_label_{k}")).strip()

    deleted = set()
    for _sec, keys in ((report or {}).get("deleted_fields") or {}).items():
        deleted.update(keys or [])
    hidden = {str(h) for h in ((report or {}).get("hidden_sections") or [])}
    by_key = {s.get("key"): s for s in sections}

    for k, (skey, label) in _FIRE_KEY_ROW.items():
        sec = by_key.get(skey)
        if not sec:
            continue
        rows = sec.get("rows") or []
        if k in deleted:
            sec["rows"] = [r for r in rows if r.get("label") != label]
        elif lbl(k):
            for r in rows:
                if r.get("label") == label:
                    r["label"] = lbl(k)
    for k, skey in _FIRE_KEY_SECTION.items():
        if skey in by_key and k in deleted:
            sections = [s for s in sections if s.get("key") != skey]
        elif skey in by_key and lbl(k):
            by_key[skey]["title"] = lbl(k)
    pv = by_key.get("purview")
    if pv:
        subs = list(pv.get("subsections") or [])
        keep = []
        for k, i in sorted(_FIRE_KEY_PURVIEW.items(), key=lambda kv: kv[1]):
            if i >= len(subs) or k in deleted:
                continue
            if lbl(k):
                subs[i] = dict(subs[i], title=lbl(k))
            keep.append(subs[i])
        pv["subsections"] = [dict(s, num=_ROMAN[n]) for n, s in enumerate(keep)]

    for bsec, skeys in _FIRE_BUILDER_SECTIONS.items():
        if bsec in hidden:
            sections = [s for s in sections if s.get("key") not in skeys]
    # Fields the surveyor added to a Builder section print in that section.
    for bsec, items in ((report or {}).get("custom_fields") or {}).items():
        items = [c for c in items or [] if isinstance(c, dict)
                 and str(c.get("value") or "").strip() and bsec not in hidden]
        skeys = _FIRE_BUILDER_SECTIONS.get(bsec)
        if not items or not skeys:
            continue
        present = [s for s in sections if s.get("key") in skeys]
        if not present:
            continue
        last = present[-1]
        if last.get("kind") == "table":
            last.setdefault("rows", []).extend(
                {"label": str(c.get("label") or "").strip() or "ADDITIONAL DETAIL",
                 "value": _gc(c.get("value"))} for c in items)
        elif last.get("kind") == "subsections":
            subs = last.setdefault("subsections", [])
            for c in items:
                subs.append({"num": _ROMAN[min(len(subs), len(_ROMAN) - 1)],
                             "title": (str(c.get("label") or "").strip() or "Additional detail").upper(),
                             "paras": _fire_paras(c.get("value")) or [_gc(c.get("value"))]})
        else:
            at = sections.index(last) + 1
            for j, c in enumerate(items):
                sections.insert(at + j, {
                    "key": "custom_" + str(c.get("key") or j), "kind": "paras",
                    "title": (str(c.get("label") or "").strip() or "Additional detail").upper(),
                    "paras": _fire_paras(c.get("value")) or [_gc(c.get("value"))]})
    # Sections the surveyor added print at the end of the report body.
    for cs in (report or {}).get("custom_sections") or []:
        if not isinstance(cs, dict) or str(cs.get("name") or "") in hidden:
            continue
        rows = [{"label": str(r.get("label") or "").strip(), "value": _gc(r.get("value"))}
                for r in cs.get("rows") or [] if isinstance(r, dict)
                and str(r.get("value") or "").strip()]
        if rows:
            sections.append({"key": "custom_section_" + str(cs.get("id") or len(sections)),
                             "kind": "table", "title": str(cs.get("name") or "").strip().upper(),
                             "rows": rows})
    return sections


def _case_photos(session_id: str) -> List[str]:
    """The photographs selected for this case in the Report Builder -- what a
    generation prints when the request names none (user_overrides 'photos')."""
    try:
        from backend.db.user_overrides_db import get_overrides
        return [p.get("path") for p in (get_overrides(session_id) or {}).get("photos", [])
                if isinstance(p, dict) and p.get("path")]
    except Exception:
        return []


def fire_builder_fields(fields: Dict[str, Any],
                        prov: Optional[Dict[str, Any]] = None,
                        photo_paths: Optional[List[str]] = None) -> Dict[str, Any]:
    """The Fire ILA fields the Report Builder is handed: for every key the
    Fire editor shows, the value THIS report prints (compose_fire_ila), plus
    `_fire_seed` so an untouched derived value keeps following the facts and
    an edited one prints verbatim. SCREEN == REPORT; zero AI."""
    from backend.rag import statement_fidelity as _SF
    out = {k: v for k, v in (fields or {}).items()
           if k not in FIRE_DERIVED_KEYS and not str(k).startswith("fire_eyewitness_intro")}
    # Reopening the Builder must retain actual policy edits/intentional blanks.
    # Untouched derived values still follow current Policy Engine evidence.
    _policy_seed = _fire_json(fields or {}, "_fire_seed") or {}
    for _key in _FIRE_KEY_PURVIEW:
        if _key in (fields or {}) and (
                str(((prov or {}).get(_key) or {}).get("source") or "") in ("manual", "user", "user_saved")
                or (_key in _policy_seed and _fire_fp(fields[_key]) != _policy_seed[_key])):
            out[_key] = fields[_key]
    # API display precedence: the Builder is handed the case record's values in their
    # fields (the caller's provenance is never mutated)
    prov = {k: (dict(v) if isinstance(v, dict) else v) for k, v in (prov or {}).items()}
    _api_changed = fire_api_display(out, prov)
    if _api_changed:
        out.update(_apply_fmt({k: out[k] for k in _api_changed if k in out}))
    # every statement's English text is its own Builder field (a second maker's
    # statement is never folded into the first)
    for i, r in enumerate(_SF.container(out.get(_SF.STATEMENT_KEY))["statements"]):
        if i and _SF.text_key(i) not in out:
            out[_SF.text_key(i)] = str(r.get("translation_english") or "")
    try:
        # the case's photographs: the preamble names photographs only when the
        # report carries them, so the Builder is handed the same fact
        _manual_statements = {k for k in out if _SF.is_text_key(k) and
                              str((prov.get(k) or {}).get("source") or "") in _SF.MANUAL_SOURCES}
        vals = compose_fire_ila({"raw_fields": _fire_fmt(dict(out), as_typed=_manual_statements),
                                 "field_provenance": prov or {},
                                 "photo_paths": list(photo_paths or [])})["values"]
    except Exception as e:
        log.warning("Fire builder values skipped: %s", e)
        return dict(fields or {})
    intro_keys = [k for k in vals if str(k).startswith("fire_eyewitness_intro")]
    out.update({k: vals.get(k, "") for k in FIRE_DERIVED_KEYS})
    out.update({k: vals[k] for k in _FIRE_KEY_PURVIEW if k in vals})
    out.update({k: vals[k] for k in intro_keys})
    out.update({k: vals[k] for k in _FIRE_SHOWN_DATA_KEYS if vals.get(k)})
    out.update({k: vals[k] for k in ("fire_construction", "fire_circumstances", "fire_nature_extent",
                "fire_newspaper_police_report", "policy_excess", "fire_time_of_loss") if k in vals})
    out.update({k: vals[k] for k in vals if _SF.is_text_key(k)})
    if vals.get("about_the_insured"):
        # the Fire presentation of the shared About the Insured (this hand-over's copy
        # only: a read never writes, and an autosave of it is not an edit -- the same
        # composition is what _builder_handed compares with)
        out["about_the_insured"] = vals["about_the_insured"]
    # Ordinary-fire excess is the selected Policy Engine value, not a stale
    # generic/terrorism candidate. Manual and API values stay reviewable.
    from backend.rag.fire_ila_intelligence import enrich as _ila_enrich
    out, _ = _ila_enrich(out, prov)
    # what the surveyor reviews (never printed): each statement's state, and the
    # affected-item rows' review issues
    out["_statement_review"] = vals.get("_statement_review") or "[]"
    out["_affected_items_issues"] = vals.get("_affected_items_issues") or "[]"
    # the composed report's consistency findings (fire_evidence.check), named in the
    # reconciliation panel too -- one surveyor note each, never printed
    from backend.rag import fire_evidence as _FE
    out[_FE.FINDINGS_KEY] = vals.get(_FE.FINDINGS_KEY) or "[]"
    out["_coverage_notes"] = _FE.with_notes(out.get("_coverage_notes"), _FE._jl(out[_FE.FINDINGS_KEY]))
    # The fingerprint of every value the Builder is HANDED -- the derived keys and
    # the narrative sections. A value that comes back with its own fingerprint is
    # untouched (an autosave of what was shown), so it never stands in front of a
    # newer narrative or a corrected fact; only a real edit does.
    seed = {k: _fire_fp(out[k]) for k in tuple(FIRE_DERIVED_KEYS) + tuple(intro_keys)}
    # A section handed BLANK is seeded too: its blank autosave is never taken for the
    # surveyor deleting a section that a later read fills (the saved blank once froze the
    # Fire ILA's Nature & Extent empty over a complete narrative).
    seed.update({k: _fire_fp(out[k]) for k in _FIRE_ILA_NARRATIVE_KEYS
                 if k not in ("fire_semantic", "fire_statement", "fire_construction_facts",
                              "fire_newspaper_police_facts")
                 and k in out})
    seed.update({k: _fire_fp(out[k]) for k in out if _SF.is_text_key(k) and str(out.get(k) or "").strip()})
    out["_fire_seed"] = json.dumps(seed)
    return out


def _amount_value_of(v):
    """Whole rupees of the first figure in `v` (repo_fill's one parser)."""
    from backend.rag.repo_fill import _amount_value
    return _amount_value(v)


def _build_report(fields, obs, schema, department, report_type, sub_type, provenance=None, deleted_fields=None):
    from backend.rag.report_schema import get_sections
    sections = get_sections(schema)

    # Smart defaults for claim-process fields that are typically "Awaited" at ILA stage
    # — these come from intimation emails or later correspondence, not policy/JIR.
    # Global: applies to any case where these fields are missing.
    _AWAITED_DEFAULT_KEYS = {
        "insurer_claim_no",
        "basis_of_reserve",
        "liability_under_policy",
    }
    # Phase 8: the reserve is the surveyor's judgement, not a fact anyone is
    # waiting on a document for. "Awaited" read as an extracted value; this is
    # an explicit prompt to the user to fill it in.
    _USER_FILL_DEFAULTS = {"preliminary_reserve": USER_FILL_PLACEHOLDER}
    fields = dict(fields)  # don't mutate caller's dict
    from backend.rag.narrative_quality import apply as _narrative_quality, validate as _validate_prose
    _writing_quality = _narrative_quality(fields)
    # The separate observation asset is also rendered. Review it without
    # mutating it or discarding findings about any main-field/manual prose.
    for _finding in _validate_prose(obs or {})["findings"]:
        if _finding not in _writing_quality["findings"]:
            _writing_quality["findings"].append(_finding)
    if _writing_quality["findings"]:
        _writing_quality.update(status="REQUIRES_SURVEYOR_REVIEW", requires_surveyor_review=True)
    fields["_narrative_quality"] = json.dumps(_writing_quality, ensure_ascii=False)
    deleted_fields = deleted_fields or {}
    deleted_by_section = {sec: set(vals or []) for sec, vals in deleted_fields.items()}
    # Global set of every deleted field key — used as a fallback so a field the
    # browser marked deleted is removed even if its section was numbered/named
    # slightly differently than the schema section.
    _deleted_all_keys = set()
    for _vals in deleted_by_section.values():
        _deleted_all_keys |= set(_vals or [])
    for k in _AWAITED_DEFAULT_KEYS:
        cur = str(fields.get(k, "")).strip()
        if not cur or cur.upper() in {"N/A", "NA", "NONE"}:
            fields[k] = "Awaited"
    for k, _ph in _USER_FILL_DEFAULTS.items():
        cur = str(fields.get(k, "")).strip()
        if not cur or cur.upper() in {"N/A", "NA", "NONE", "AWAITED"}:
            fields[k] = _ph

    # v22: certain "must-show" fields (survey particulars) should NEVER be
    # filtered even when value is N.A. — the surveyor needs to assert the field
    # was actually addressed (e.g. "No reason for delay" is meaningful info).
    _MUST_SHOW_FIELDS = {"reason_of_delay", "is_different_than_intended"}

    sections_data = {}
    for sec_name, fdefs in sections.items():
        if "OCCURRENCE" in sec_name.upper(): continue
        sec_deleted = deleted_by_section.get(sec_name, set()) | _deleted_all_keys
        rows = []
        for fdef in fdefs:
            if fdef.key in sec_deleted:
                continue
            val = _strip_md(_fix_spacing(str(fields.get(fdef.key, ""))))
            # Skip only truly EMPTY fields. A surveyor who deliberately typed
            # "na" / "N/A" / "none" / "-" in the browser wants it shown, so those
            # are NOT treated as empty anymore (previously they were filtered out,
            # which silently dropped Security details, Place Held At, etc.).
            val_check = val.strip().lower() if val else ""
            if not val_check or val_check == "null":
                # v22: must-show fields stay even with N.A. value
                if fdef.key in _MUST_SHOW_FIELDS:
                    if not val_check:
                        val = "No"  # default to "No" instead of blank
                    rows.append({"label":fdef.label,"value":val,"key":fdef.key,"nested_table":fdef.nested_table})
                    continue
                # Exception: nested tables (sum_insured, item_spec) may still render
                if not fdef.nested_table:
                    continue
            rows.append({"label":fdef.label,"value":val,"key":fdef.key,"nested_table":fdef.nested_table})
        if rows: sections_data[sec_name] = rows

    # ── FSR v19/v20: remap schema section keys to FSR numbering ─────────────
    # Schema sections come back numbered for ILA (2.APPOINTMENT, 3.LOSS, 4.PROJECT,
    # 5.SECURITY, 6.SURVEY, 7.PREAMBLE, 8.OBSERVATIONS). FSR needs them shifted
    # by +1 (3.APPOINTMENT, 4.LOSS, 5.PROJECT, 6.SECURITY, 7.SURVEY, 8.PREAMBLE,
    # 9.OBSERVATIONS) because Section 2 is now POLICY PARTICULARS.
    # Also remap deleted_by_section keys so subsequent lookups use the new names.
    _is_fsr_prep = (report_type or "").upper() == "FSR"
    if _is_fsr_prep:
        _SECTION_REMAP_FSR = {
            "2. APPOINTMENT DETAIL":             "3. APPOINTMENT DETAIL",
            "3. LOSS DETAILS":                    "4. LOSS DETAILS",
            "4. PROJECT DETAILS":                 "5. PROJECT DETAILS",
            "5. DETAIL ABOUT THE SECURITY":       "6. DETAIL ABOUT THE SECURITY",
            "6. SURVEY PARTICULARS":              "7. SURVEY PARTICULARS",
            "7. PREAMBLE":                        "8. PREAMBLE",
            "8. OCCURRENCE OF LOSS & OBSERVATIONS": "9. OCCURRENCE OF LOSS & OBSERVATIONS",
        }
        # Remap sections_data — preserve insertion order for any other sections
        _remapped = {}
        for _old_k, _rows in sections_data.items():
            _new_k = _SECTION_REMAP_FSR.get(_old_k, _old_k)
            _remapped[_new_k] = _rows
        sections_data = _remapped
        # Remap deleted_by_section keys too
        _remapped_del = {}
        for _old_k, _vals in deleted_by_section.items():
            _new_k = _SECTION_REMAP_FSR.get(_old_k, _old_k)
            _remapped_del[_new_k] = _vals
        deleted_by_section = _remapped_del

    # ── Build Policy Purview as combined bullet points ──
    pp_parts = []
    pp_fields = [
        ("pp_cause_of_loss", "CAUSE OF LOSS"),
        ("pp_policy_validity", "POLICY VALIDITY"),
        ("pp_place_risk_location", "PLACE (RISK LOCATION)"),
        ("pp_property_covered", "PROPERTY (ITEM COVERED)"),
        ("pp_risk_occupancy", "RISK OCCUPANCY"),
        ("pp_insurable_interest", "INSURABLE INTEREST"),
        ("pp_fir_section", "FIR/POLICE SECTION"),
    ]
    for pp_key, pp_label in pp_fields:
        pp_val = (fields.get(pp_key, "") or "").strip()
        if pp_val and pp_val.upper() not in ("N/A", "NA", "NONE", ""):
            pp_parts.append(f"• <b>{pp_label}</b>: {pp_val}")
    if pp_parts:
        fields["pp_combined"] = "\n\n\n".join(pp_parts)  # Triple newline for generous spacing

    # ── Inject non-schema fields that exist in raw_fields ──
    # These are new fields added in FIELD_SECTIONS but not in report_schema.py
    # Map each key to its section and label.
    # Note: FSR uses different section structure (v19) — see below.
    _is_fsr_prep = (report_type or "").upper() == "FSR"
    if _is_fsr_prep:
        # FSR v19: Section 1 = Insured only (slim); Section 2 = Policy Particulars (NEW).
        # All sections 2-9 from ILA shift by +1 except OBSERVATIONS which becomes 9.
        _EXTRA_FIELDS = {
            "1. INSURED DETAIL": [
                ("about_the_insured", "About the Insured"),
                ("insured_claim", "Insured's Claim"),
            ],
            "8. PREAMBLE": [
                ("preamble", "Preamble"),
            ],
            "9. OCCURRENCE OF LOSS & OBSERVATIONS": [
                ("nature_extent_of_damage", "Nature and Extent of Damage/Loss"),
                ("observation_and_findings", "Observation and Findings"),
                ("provision_amount", "Provision Amount"),
            ],
        }
    else:
        # ILA — unchanged
        _EXTRA_FIELDS = {
            "1. INSURED DETAIL": [
                ("about_the_insured", "About the Insured"),
                ("insured_claim", "Insured's Claim"),
            ],
            "9. POLICY LIABILITY": [
                ("pp_combined", "Policy Purview"),
            ],
            "7. PREAMBLE": [
                ("preamble", "Preamble"),
            ],
            "8. OCCURRENCE OF LOSS & OBSERVATIONS": [
                ("nature_extent_of_damage", "Nature and Extent of Damage/Loss"),
                ("observation_and_findings", "Observation and Findings"),
                ("provision_amount", "Provision Amount"),
            ],
            "10. REMARKS": [
                ("status", "Status"),
            ],
        }
    for sec_name, extra_fields in _EXTRA_FIELDS.items():
        if sec_name not in sections_data:
            sections_data[sec_name] = []
        existing_keys = {r["key"] for r in sections_data[sec_name]}
        for key, label in extra_fields:
            if key in deleted_by_section.get(sec_name, set()):
                continue
            val = fields.get(key, "")
            if val and val.strip() and key not in existing_keys:
                sections_data[sec_name].append({
                    "label": label, "value": _strip_md(str(val)), "key": key, "nested_table": None
                })

    # ── FSR v19: build the new Section 2 "POLICY PARTICULARS" ─────────────────
    # Pulls policy_no/type_of_policy/policy_period/SI rows/policy_excess/co_insurance
    # /5 bullet fields out of Section 1 (or directly from fields). The PDF renderer
    # treats this as a regular section so all existing styles/page-break logic apply.
    if True:  # v2: POLICY PARTICULARS built for BOTH ILA and FSR
        # Keys that LEFT Section 1 and now belong in Section 2 (Policy Particulars)
        _SEC2_KEYS = {
            "policy_no", "type_of_policy", "policy_period",
            "sum_insured_table", "sum_insured_md_fire", "sum_insured_md_mb",
            "sum_insured_bi_fire", "sum_insured_bi_mb", "sum_insured_item",
            "sum_insured_total", "sum_insured_loi",
            "policy_excess",
        }
        # Remove these keys from Section 1 sections_data (they move to Section 2)
        if "1. INSURED DETAIL" in sections_data:
            sections_data["1. INSURED DETAIL"] = [
                r for r in sections_data["1. INSURED DETAIL"]
                if r.get("key") not in _SEC2_KEYS
            ]
        # Build Section 2 from scratch — preserve insertion order
        _sec2 = []
        _sec2_label_map = [
            ("policy_no",      "Policy No."),
            ("type_of_policy", "Type of Policy"),
            ("policy_period",  "Policy Period"),
        ]
        for _k, _lbl in _sec2_label_map:
            if _k in deleted_by_section.get("2. POLICY PARTICULARS", set()):
                continue
            _v = fields.get(_k, "")
            if _v and str(_v).strip():
                _sec2.append({"label": _lbl, "value": _strip_md(str(_v)),
                              "key": _k, "nested_table": None})
        # ── Sum Insured: ONE nested table, not one flat row per figure ───────
        # The policy schedule is a table with a hierarchy; printing it as
        # "Sum Insured — <desc>: <amount>" lines threw that structure away and
        # silently dropped every row the policy printed without a figure. Both
        # renderers take the nested-table branch on key "sum_insured_table" and
        # build the 3-column table from _normalize_si_rows(); this row only has
        # to mark that the section is present.
        # Per-row deletions from the report builder still apply: the deleted
        # si_ai_row_* keys are handed to the normalizer through raw.
        _si_deleted = sorted(k for k in deleted_by_section.get("2. POLICY PARTICULARS", set())
                             if str(k).startswith("si_ai_row_"))
        if _si_deleted:
            import json as _jsi_del
            fields["_si_deleted_keys"] = _jsi_del.dumps(_si_deleted)
        if _normalize_si_rows(fields) and \
           "sum_insured_table" not in deleted_by_section.get("2. POLICY PARTICULARS", set()):
            _sec2.append({
                "label": "Sum Insured",
                "value": "",              # value lives in the nested table
                "key": "sum_insured_table",
                "nested_table": [list(_SI_HEADER)],
            })
        # Applicable Limits / Sub-limits (POLICY_ENGINE=v2, plan 17 Q4): a
        # separate row, never a Sum Insured line. v1 never writes the field.
        _al_val = _applicable_limits_text(fields.get("policy_applicable_limits", ""))
        if _al_val and "policy_applicable_limits" not in deleted_by_section.get("2. POLICY PARTICULARS", set()):
            _sec2.append({"label": "Applicable Limits / Sub-limits", "value": _al_val,
                          "key": "policy_applicable_limits", "nested_table": None})
        # Policy Excess
        _pe_val = fields.get("policy_excess", "")
        if _pe_val and str(_pe_val).strip() and \
           "policy_excess" not in deleted_by_section.get("2. POLICY PARTICULARS", set()):
            _sec2.append({"label": "Policy Excess",
                          "value": _strip_md(str(_pe_val)),
                          "key": "policy_excess", "nested_table": None})
        # Co-Insurance Details — render as a nested table (3 cols: S.No / Insurer / %)
        _coi_raw = fields.get("co_insurance_rows", "")
        if _coi_raw and str(_coi_raw).strip() and \
           "co_insurance_rows" not in deleted_by_section.get("2. POLICY PARTICULARS", set()):
            try:
                import json as _jcoi2
                _coi_parsed = _jcoi2.loads(_coi_raw)
                if isinstance(_coi_parsed, list) and _coi_parsed:
                    _coi_table_rows = [["S. No.", "Insurers", "%"]]
                    for _r in _coi_parsed:
                        _coi_table_rows.append([
                            str(_r.get("sno", "")),
                            str(_r.get("insurer", "")),
                            str(_r.get("percent", "")),
                        ])
                    _sec2.append({
                        "label": "Co-Insurance Details",
                        "value": "",  # value carried in nested_table
                        "key": "co_insurance_rows",
                        "nested_table": _coi_table_rows,
                    })
            except Exception:
                pass
        # 5 bullet-style fields — pulled as long text, renderer handles bullets
        for _bkey, _blbl in [
            ("policy_excess_inventory", "Excess provisions recorded in the policy"),
            ("applicable_excess", "Applicable excess"),
            ("policy_reference_values", "Recorded policy values — applicability requires confirmation"),
            ("policy_clauses",      "Clauses"),
            ("policy_warranties",   "Warranties"),
            ("policy_conditions",   "Conditions"),
            ("policy_exclusions",   "Exclusions"),
            ("policy_addon_covers", "Covers / Add-on Covers"),
        ]:
            if _bkey in deleted_by_section.get("2. POLICY PARTICULARS", set()):
                continue
            _v = fields.get(_bkey, "")
            if _v and str(_v).strip():
                _sec2.append({"label": _blbl,
                              "value": _strip_md(str(_v)),
                              "key": _bkey, "nested_table": None})
        if _sec2:
            sections_data["2. POLICY PARTICULARS"] = _sec2

    return {
        "department":department,"report_type":report_type,"sub_type":sub_type,
        "generated_at":datetime.now().strftime("%d-%m-%Y"),
        "ref_no":fields.get("insurer_claim_no",""),
        "issuer":{"name":"AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT LTD",
                  "formerly":"Formerly M/s A.K. Govil & Associates",
                  "address":"14 A, Factory Road, C Block Basement, Near Safdarjung Hospital, Ring Road, New Delhi-110 029",
                  "license":"IRDA/CORP/SLA-200176 Valid up to 02-10-2028","cin":"U66220DL2025PTC454794",
                  "pan":"ABDCA7033N","gst":"07ABDCA7033N1ZH","email":"survey@akgsurveyor.com",
                  "tel":"011-26190298","website":"www.akgsurveyor.com"},
        "sections":sections_data,
        "observations":{"incident_in_brief":_strip_md(obs.get("incident_in_brief","") or fields.get("incident_in_brief","")),
                        "our_observations": _strip_md(obs.get("our_observations","")  or fields.get("our_observations","")),
                        "cause_of_loss":    _strip_md(obs.get("cause_of_loss","")     or fields.get("cause_of_loss",""))},
        "raw_fields":fields,"field_provenance":provenance or {},"quality":{},"deleted_fields":deleted_fields,
        "narrative_quality": _writing_quality,
    }


def _extract_cause_phrase(cause_text: str, affected: str = "") -> str:
    """Extract a concise cause phrase suitable for the 'Regarding' line.

    The AI-generated cause_of_loss is often a multi-sentence paragraph beginning
    with framing language like "Based on our preliminary survey findings..."
    which makes for a nonsensical 'Regarding: caused due to Based on our...'.
    This function extracts just the actual cause keyword + immediate context.
    """
    if not cause_text:
        return f"damage to {affected}" if affected else "loss/damage"

    txt = re.sub(r"\s+", " ", cause_text.strip())

    # Pattern A: "cause of loss is/was [attributed/due] to <X>"
    m = re.search(
        r"(?:cause(?:\s*of\s*loss)?\s*(?:is|was|being)?\s*"
        r"(?:attributed\s*to\s*|due\s*to\s*|attributable\s*to\s*)?)"
        r"((?:fire|theft|burglary|flood|earthquake|storm|cyclone|hailstorm|"
        r"lightning|explosion|short[\s\-]circuit|impact\s*damage|riot|strike|"
        r"malicious\s*damage|vandalism|breakdown|leakage|collapse|subsidence|"
        r"water\s*damage)"
        r"[^\.,;\n]{0,80})",
        txt, re.I)
    if m:
        return m.group(1).strip().rstrip(" ,;:")

    # Pattern B: First cause keyword + immediate object
    m = re.search(
        r"\b((?:fire|theft|burglary|flood|storm|cyclone|short\s*circuit|"
        r"explosion|impact|breakdown|leakage|collapse|earthquake|lightning)"
        r"[^\.,;\n]{0,60})",
        txt, re.I)
    if m:
        return m.group(1).strip().rstrip(" ,;:")

    # Pattern C: Strip framing language + take first ~20 words
    cleaned = re.sub(
        r"^(?:Based\s*on[^,\.]*[,\.]\s*"
        r"|As\s*per[^,\.]*[,\.]\s*"
        r"|During\s*(?:the|our)[^,\.]*[,\.]\s*"
        r"|On\s*(?:the|our)\s*survey[^,\.]*[,\.]\s*)",
        "", txt, flags=re.I).strip()
    first_sent = cleaned.split(".")[0]
    words = first_sent.split()
    if len(words) <= 22:
        return first_sent.strip(" ,;:")
    return " ".join(words[:22]).rstrip(" ,;:") + "..."


# 42 -- _build_regarding_text (the old long narrative Regarding builder) was
# deleted: the Regarding line is now the deterministic 3-line contract in
# _compose_regarding_v2, and a manual header override is used verbatim.

# ── Report Builder edits: only a CHANGED value is the user's ─────────────────
# The Builder posts EVERY field it holds (views/report/payload.py), not just
# the ones the surveyor touched. Stamping all of them "manual" printed USER /
# "Report Builder edit" provenance on untouched extracted values, and hid the
# real source of every one. A value is a user edit only when it differs from
# the value the Builder was HANDED, compared after formatting-only differences
# (whitespace, line endings, list markers, <b> markup, JSON spacing, empty vs
# missing) are removed. Words, figures and punctuation inside a line are
# compared as they are: those are business content.
_BUILDER_MARK_RE = re.compile(r"^\s*(?:[•◦➤►‐*]|-(?=\s))\s*")


def _builder_norm(v) -> str:
    if v is None:
        return ""
    s = str(v)
    t = s.strip()
    if t[:1] in "[{":
        try:
            o = json.loads(t)
            return "" if o in ([], {}) else json.dumps(o, sort_keys=True, ensure_ascii=False)
        except (ValueError, TypeError):
            pass
    lines = []
    for ln in re.sub(r"</?b>", "", s).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        ln = re.sub(r"\s+", " ", _BUILDER_MARK_RE.sub("", ln)).strip()
        if ln:
            lines.append(ln)
    # where a line breaks is formatting too: the Builder is handed text with
    # source visual wraps joined (report_text.collapse_source_soft_wraps), and an
    # autosave carrying the old breaks is not an edit
    return " ".join(lines)


def builder_value_changed(handed, sent) -> bool:
    """True when the Builder's value is a real edit of the value it was handed."""
    return _builder_norm(handed) != _builder_norm(sent)


def _builder_handed(req: "ReportRequest", fields: Dict[str, Any],
                    prov: Dict[str, Any]) -> Dict[str, Any]:
    """The values the Report Builder was handed for this case and report type
    (/report/prefetch/{sid}, /report/fields): the same composition, zero AI."""
    handed = dict(fields)
    rtype = (req.report_type or "ILA").upper()
    try:
        if rtype != "FSR" and not _is_fire_ila(req.department, rtype):
            finalise_ila_occurrence(handed)
        handed = _with_regarding_full(handed, prov, fire=_fire_dept(req.department))
        if _is_fire_ila(req.department, rtype):
            handed = fire_builder_fields(handed, prov, req.photo_paths if req.photo_paths is not None
                                         else _case_photos(req.session_id))
        elif _is_fire_fsr(req.department, rtype):
            from backend.rag.fire_fsr import builder_fields as _bfsr_fields
            handed = _bfsr_fields(handed, prov)
    except Exception as e:
        log.debug("builder baseline composition skipped: %s", e)
    return handed


# Produced by the SERVER on every read / generation -- the Fire read-time evidence
# (repo_fill.fire_read_evidence), the narrative guard's records and the narrative asset's own
# marker and semantic record. The Builder only echoes them back; a posted or DB-saved copy is
# an earlier read's output, never an edit, and must never replace what the current facts
# produce (a stale echo froze yesterday's item rows over today's evidence). The case's
# `source_revision` is one too: the narrative's freshness AND every release-review record are
# bound to the server's revision, so an echo of an older one can neither re-open the review
# nor make a record made on older evidence count. So are the Fire source review, equipment
# evidence and property schedule the prefetch writes: an emptied echo never clears a finding.
_SERVER_DERIVED_KEYS = frozenset({
    "_fire_book_count", "_narrative_status",
    "fire_item_rows_source", "fire_semantic", "narrative_asset", "source_revision",
    "fire_construction_facts", "fire_newspaper_police_facts",
    "_statement_detected", "_appointment_evidence", "_incident_locations", "_claim_bill_check",
    "_survey_attendees", "_survey_attendees_text", "_untranslated_item_rows", "_event_times",
    "_narrative_support", "_fire_evidence_package", "_narrative_consistency",
    "_fire_source_review_notes", "_fire_equipment_evidence", "_fire_property_schedule",
    # the reconciliation's surveyor notes are the current facts' own: a Builder / DB-saved copy
    # of an earlier read (autosaved with every field) never replaces them; the order amounts
    "_coverage_notes", "_fact_conflicts", "_order_amounts",
    # the survey visits, the narrative's visit basis and the common narrative's evidence
    # state are the server's own derived facts: an echo never replaces them
    "_survey_visits", "_survey_visits_basis", "_common_narrative_basis", "_common_narrative_stale",
    # the Bajaj General Fire FSR's bank readings, its water-level record, the case's documents by
    # kind and the enclosure suggestion built on them (fire_fsr)
    "_fsr_bank_candidates", "fsr_water_level_facts", "_fsr_documents", "_fsr_enclosure_suggestions"})


def _apply_builder_edits(req: "ReportRequest", fields: Dict[str, Any],
                         prov: Dict[str, Any], sent: Dict[str, Any]) -> List[str]:
    """Apply the Builder's values; mark USER provenance only on a real edit.
    Returns the keys recorded as user edits."""
    handed = _builder_handed(req, fields, prov)
    try:
        seed = json.loads((sent or {}).get("_fire_seed") or "{}")
    except (TypeError, ValueError):
        seed = {}
    seed = seed if isinstance(seed, dict) else {}
    edited: List[str] = []
    for k, v in (sent or {}).items():
        if v is None:
            continue
        v = str(v)
        if k == FIRE_LANG_REMOVED_KEY or k in _SERVER_DERIVED_KEYS:
            continue          # server-derived: a posted copy never replaces the current one
        if str(k).startswith("_"):
            # Builder metadata (_fire_seed, _label_*, _header_overrides, the
            # surveyor-only notes): carried as sent, never a field edit.
            fields[k] = v
            continue
        if k == "fire_statement":
            # the statement RECORD (source, hashes, segments, automated checks) is
            # derived from the source, never typed: the Builder edits the statement's
            # English text keys and approves them; an echoed copy of the record is
            # never an edit and never replaces the current one
            continue
        if not builder_value_changed(handed.get(k), v):
            continue                  # untouched: canonical value + its provenance
        if k in seed and _fire_fp(v) == seed[k]:
            # exactly what the Builder was handed when it seeded this value: an
            # autosave of an older composition / narrative, not an edit
            continue
        if _fire_fp(v) in ((prov.get(k) or {}).get("superseded_fp") or ()):
            # the model text the evidence contract rejected, as an older Builder held
            # it: an autosave, never the surveyor's own reading -- it never prints
            continue
        original = fields.get(k)
        original_provenance = dict(prov.get(k) or {})
        fields[k] = v
        prov[k] = {"source": "manual", "original_value": original,
                   "original_provenance": original_provenance}
        edited.append(k)
    return edited


def _fill_from_field_cache(fields, prov, cached):
    """Fill BLANK fields from the case's cached COMMON fields (the other report
    type's run). A POLICY_ENGINE=v2 field set (it carries _policy_derivation) is
    never filled on a key the engine owns: a policy key it left blank is a
    decision (e.g. excess requires confirmation), never a hole."""
    owned = ()
    if fields.get("_policy_derivation"):
        from backend.policy_engine.adapter import OWNED_KEYS as owned
    for k, v in (cached or {}).items():
        if k not in owned and v and not str(fields.get(k, "")).strip():
            fields[k] = str(v)
            prov[k] = {"source": "field_cache"}


def _generate_report_impl(req: ReportRequest) -> Dict[str,Any]:
    from backend.rag.ingestion import IngestionPipeline
    from backend.rag.report_schema import get_schema
    req.department, req.report_type, req.sub_type = _profile_or_409(
        req.session_id, req.department, req.report_type, req.sub_type)
    try:
        schema = get_schema(req.department, req.report_type, req.sub_type)
    except ValueError as exc:
        if str(exc).startswith('REPORT_PROFILE_UNSUPPORTED:'):
            from backend.rag.report_contract import diagnostic
            raise HTTPException(422, diagnostic('REPORT_PROFILE_UNSUPPORTED', 'PRE_INGEST',
                                detail=str(exc), confirmation_required=False)) from exc
        raise
    pipeline = IngestionPipeline(req.session_id)
    prefetch = pipeline.get_report_prefetch(req.department) or {}
    # NEVER re-run AI here — use cached prefetch or empty fields.
    # manual_fields from the UI always contain the user-edited values which take precedence.
    fields = dict(prefetch.get("fields") or {})
    # The conflicts as the RECONCILIATION reported them: the release gate reads this
    # copy, never one a client posts back (an emptied list would hide a conflict).
    _reported_conflicts = str(fields.get("_fact_conflicts") or "")
    _fsr_insurer: Dict[str, Any] = {}        # Bajaj General Fire FSR: the insurer check on the server's copy
    prov   = dict(prefetch.get("field_provenance") or {})
    obs    = prefetch.get("detailed_observations") or {}

    # Cross-report-type carry-over: pull COMMON fields cached from the OTHER
    # report type for this case (FSR ↔ ILA). Only fills blanks — anything the
    # current prefetch already has, and the user's manual edits below, win.
    try:
        from backend.rag.field_cache import load_common_fields as _fc_load
        from backend.rag.report_prefetch import field_cache_current
        from backend.rag.repo_narrative import COMMON_NARRATIVE_KEYS as _cn_keys
        _ref_for_cache = fields.get("ref_no", "") or fields.get("akg_ref", "")
        # only a cache saved from the documents this report is built from; never a common
        # narrative section (the prefetch's own, bound to its evidence revision) -- a blank
        # left by fresh evidence is never filled with an earlier report's value
        if _ref_for_cache and field_cache_current(_ref_for_cache, req.session_id,
                                                  prefetch.get("evidence_inventory")):
            _fill_from_field_cache(fields, prov, {k: v for k, v in (_fc_load(_ref_for_cache) or {}).items()
                                                  if k not in _cn_keys})
    except Exception as _e:
        log.debug("Field cache load skipped: %s", _e)

    # FSR/ILA narrative rule: FSR regenerates rich preamble+occurrence from the
    # on-disk repo; ILA copies them from an existing FSR.json. Runs before
    # manual edits so the user's edits still take final precedence.
    try:
        from backend.llm.router import case_scope
        with case_scope(req.session_id, "report_narrative",
                        report_type=(req.report_type or "ILA").upper()):
            _resolve_narrative(req, fields, prov, obs, generate=False)
    except Exception as _e:
        log.debug("Narrative resolution skipped: %s", _e)
    if _fire_dept(req.department):
        # the Fire ILA's read-time reconciliation (repo_fill.fire_read_evidence: the
        # peril / incident site / appointment the case record and the documents state
        # differently) is server-computed from the stored evidence and joins the
        # gate's copy here -- still never a copy a client posts back
        _reported_conflicts = str(fields.get("_fact_conflicts") or "")
        if _is_fire_fsr(req.department, req.report_type):
            # the Bajaj General Fire FSR: a policy of ANOTHER insurer than the one this format prints,
            # read from the server's own copy of the case before any edit -- a FINAL issue waits for
            # the surveyor's attributed confirmation (fire_fsr.insurer_check)
            from backend.rag import fire_fsr as _BFI
            _fsr_insurer = _BFI.insurer_check(fields, prov)
            _reported_conflicts = _replace_notes(_reported_conflicts, (_BFI.INSURER_CONFLICT_TAG,),
                                                 _fsr_insurer["conflicts"])

    from backend import strict_runtime as SR
    SR.checkpoint(req.session_id)

    # the surveyor's saved edits made against EARLIER evidence (named, never replaced),
    # read against the fields as handed -- before this request's edits are applied
    _stale_edits = stale_edit_review(req.session_id, req.department, req.report_type, dict(fields), dict(prov))
    if req.manual_fields:
        _user_keys = _apply_builder_edits(req, fields, prov, req.manual_fields)
    else:
        _user_keys = []
    if _stale_edits:
        fields["_coverage_notes"] = _replace_notes(fields.get("_coverage_notes"), (STALE_EDIT_TAG,),
                                                   _stale_edit_notes(_stale_edits))
    fields = (_fire_fmt(fields, as_typed=set(_user_keys)) if _fire_dept(req.department)
              else _apply_fmt(fields, as_typed=set(_user_keys)))
    clean_obs = {k:_strip_md(str(obs.get(k) or fields.get(k,"")))
                 for k in ("incident_in_brief","our_observations","cause_of_loss")}
    # Load user overrides from DB (merge with request overrides)
    try:
        from backend.db.user_overrides_db import get_overrides
        db_overrides = get_overrides(req.session_id)
    except Exception:
        db_overrides = {}

    # Request takes precedence over DB for each override category
    custom_fields    = req.custom_fields    if req.custom_fields    is not None else db_overrides.get("custom_fields", {})
    custom_sections  = req.custom_sections  if req.custom_sections  is not None else db_overrides.get("custom_sections", [])
    hidden_sections  = req.hidden_sections  if req.hidden_sections  is not None else db_overrides.get("hidden_sections", [])
    photo_paths      = req.photo_paths      if req.photo_paths      is not None else [
        p.get("path") for p in db_overrides.get("photos", []) if p.get("path")
    ]
    header_overrides = req.header_overrides if req.header_overrides is not None else db_overrides.get("header_overrides", {})

    # Also apply field_overrides from DB if manual_fields wasn't given -- through
    # the SAME rule as a Builder post: only a real edit (a value that differs from
    # what the Builder is handed now and from what it was handed when saved) wins.
    from backend.db.user_overrides_db import report_fields as _profile_edits
    _saved_edits = _profile_edits(db_overrides, req.department, req.report_type)
    if _saved_edits:
        _apply_builder_edits(req, fields, prov,
                             {k: v for k, v in _saved_edits.items() if v is not None and k not in _user_keys})

    # Explicit Report Builder selections are applied LAST, after manual_fields
    # and after the stored field_overrides — see _apply_report_selections for
    # why anything earlier is overwritten by the editor's own copy of the same
    # keys. Only the keys it touched are re-normalised (a second full
    # _apply_fmt pass over already-formatted prose is not idempotent).
    try:
        _sel_keys = _apply_report_selections(req.session_id, fields, prov)
        if _sel_keys:
            fields.update(_apply_fmt({k: fields[k] for k in _sel_keys
                                      if k in fields}))
    except Exception as _e:
        log.debug("Clause selections skipped: %s", _e)

    if _fire_dept(req.department):
        # API DISPLAY PRECEDENCE (Fire ILA, and the Bajaj General Fire FSR): after every edit, cache fill and selection, each
        # API-managed field holds the case record's value (or its authorized override); a
        # displaced value stays in provenance. The conflicts it leaves open are
        # server-computed and join the release gate's copy.
        _api_keys = fire_api_display(fields, prov)
        if _api_keys:
            fields.update(_apply_fmt({k: fields[k] for k in _api_keys if k in fields}))
        _reported_conflicts = _replace_notes(_reported_conflicts, _FIRE_API_CONFLICT_TAGS,
                                             fire_api_conflicts(fields, prov))
    # the surveyor's own narrative text prints as typed; what in it only the statement
    # records is named to them (surveyor-only, never printed, never rewritten)
    _edit_review = (_review_fire_edits(req.session_id, fields, prov)
                    if _fire_dept(req.department) else [])

    # The FINAL ILA occurrence asset, composed ONCE, here — after the manual
    # edits and the Report Builder's selections, before the report object is
    # built. Both renderers then print what is in raw_fields, unchanged.
    # Idempotent: a value the Builder already finalised passes through as it is,
    # including one the surveyor edited.
    if ((req.report_type or "ILA").upper() != "FSR"
            and not _is_fire_ila(req.department, req.report_type)):
        try:
            finalise_ila_occurrence(fields)
        except Exception as _e:
            log.warning("ILA occurrence finalisation skipped: %s", _e)

    # RELEASE GATE: a draft may carry unresolved material conflicts; a FINAL issue
    # needs every critical one confirmed or acknowledged by the surveyor -- an
    # attributed record, never a value typed into a field.
    from backend.rag.evidence_reconcile import confirmation_status, CONFIRMATIONS_KEY
    _release = confirmation_status({"_fact_conflicts": _reported_conflicts},
                                   fields.get(CONFIRMATIONS_KEY))
    if req.finalize and _release["unconfirmed_critical"]:
        from backend.rag.report_contract import diagnostic
        raise HTTPException(409, dict(diagnostic(
            "CONFLICT_CONFIRMATION_REQUIRED", "PRE_RENDER",
            detail="%d material conflict(s) are neither confirmed nor acknowledged; the "
                   "report can be issued as a draft" % len(_release["unconfirmed_critical"]),
            confirmation_required=True),
            conflicts=[{k: c[k] for k in ("id", "tag", "note")}
                       for c in _release["unconfirmed_critical"]]))
    # STATEMENT GATE (Fire ILA, statement_fidelity): a genuine statement must be in
    # the report, complete, and its English text verified against its source -- an
    # explicit, attributed approval of THIS text (or an English statement read word
    # for word from digital text); unreadable passages resolved or accepted as such.
    # A draft is issued with the statement labelled; hiding the section never
    # satisfies the gate, and the case record's own status (FINAL) never bypasses it.
    _stmt_blockers: List[Dict[str, str]] = []
    if _is_fire_ila(req.department, req.report_type):
        from backend.rag import statement_fidelity as _SFG
        _del = set()
        for _dk in (req.deleted_fields or {}).values():
            _del.update(_dk or [])
        _stmt_blockers = _SFG.release_blockers(_SFG.statement_views(
            fields, prov, deleted=_del,
            hidden="3. REPORT NARRATIVE" in {str(h) for h in (hidden_sections or [])}))
        if req.finalize and _stmt_blockers:
            from backend.rag.report_contract import diagnostic
            raise HTTPException(409, dict(diagnostic(
                "STATEMENT_REVIEW_REQUIRED", "PRE_RENDER",
                detail="the statement of record is not ready for a FINAL issue: "
                       + " | ".join(b["detail"] for b in _stmt_blockers)
                       + " - the report can be issued as a draft",
                confirmation_required=True), statement_blockers=_stmt_blockers))

    # PRE_RENDER: the canonical report state both renderers print (telemetry:
    # record_gate never raises and never changes a printed value)
    from backend.rag.doc_repo import load_repo as _ledger_repo
    from backend.rag.fact_audit import record_gate
    record_gate(_ledger_repo(req.session_id) or {}, fields, req.department, 'PRE_RENDER')
    report = _build_report(fields, clean_obs, schema, req.department, req.report_type, req.sub_type, prov, req.deleted_fields)
    report["quality"] = _compute_completeness(fields, schema)
    from backend.rag.report_contract import lint_text
    report['quality']['narrative_lint'] = {k: flags for k in _narrative_keys(req.report_type, req.department)
                                         if (flags := lint_text(str(fields.get(k) or '')))}
    try:
        # Which engine / derived algorithm produced the data this report prints,
        # and which narrative asset it reused. Recorded, never printed.
        from backend.rag.derived_version import engine_status as _engine_status
        report["generation_meta"] = dict(
            _engine_status(), prefetch_stamp=str(fields.get("_derived_version") or ""),
            prefetch_updated_at=str(prefetch.get("updated_at") or ""),
            prefetch_engine=prefetch.get("engine") or {},
            narrative_asset=str(fields.get(NARRATIVE_ASSET_KEY) or ""))
    except Exception as _e:
        log.debug("generation metadata skipped: %s", _e)
    # surveyor / audit record of the release decision -- never printed
    report["release"] = {
        "state": "FINAL" if req.finalize else (
            "DRAFT_UNRESOLVED_CONFLICTS" if _release["unconfirmed_critical"] else
            "DRAFT_STATEMENT_REVIEW_PENDING" if _stmt_blockers else "DRAFT"),
        "unconfirmed_critical": [{k: c[k] for k in ("id", "tag", "note")}
                                 for c in _release["unconfirmed_critical"]],
        "confirmations": [dict(c["confirmation"], note=c["note"]) for c in _release["conflicts"]
                          if c.get("confirmation")],
        "rejected_confirmations": _release["rejected"]}
    # edits made against earlier evidence: recorded with every report (Fire ILA: in the release review)
    report["release"]["stale_edits"] = _stale_edits
    if _is_fire_ila(req.department, req.report_type):
        report["release"]["statement_blockers"] = _stmt_blockers
        report["release"]["narrative_edit_review"] = _edit_review
    report["custom_fields"]    = custom_fields
    report["custom_sections"]  = custom_sections
    report["hidden_sections"]  = hidden_sections
    report["photo_paths"]      = photo_paths
    report["header_overrides"] = header_overrides
    # Final factual normalization belongs to generation, before the immutable
    # snapshot and before either renderer sees it.
    _canonical_party_fields(report)
    _revalidate_location(report)
    _reconcile_report_measurements(report)
    report['canonical_snapshot'] = 'global1'
    if _is_fire_ila(req.department, req.report_type):
        # The ONE Fire ILA model both renderers print, and its provenance.
        # Deterministic, zero AI. Both renderers consume this saved model.
        report["fire_ila"] = compose_fire_ila(report)
        # NARRATIVE REVIEW GATE: the report AS COMPOSED -- its cross-section consistency
        # findings (fire_evidence.check) and the review of the surveyor's own narrative
        # text -- through the SAME attributed records as the conflicts. A CRITICAL or MAJOR
        # item with no valid record leaves the report a draft; a FINAL issue is refused.
        _release_review(report, fields, _reported_conflicts, _edit_review, _stmt_blockers,
                        finalize=bool(req.finalize), stale_edits=_stale_edits)
    elif _is_fire_fsr(req.department, req.report_type):
        # The ONE Bajaj General Fire FSR model both renderers print (fire_fsr.compose): its issue
        # date is fixed here, in India's time, and travels with the saved revision.
        from backend.rag import fire_fsr as _BFSR
        report["issue_date"] = _BFSR.issue_date()
        report[_BFSR.MODEL_KEY] = _BFSR.compose(report)
        _bm = report[_BFSR.MODEL_KEY]
        # INSURER GATE (this format): the policy's insurer as the SERVER's copy of the case reads it (a
        # Builder post never changes it). A policy of another insurer is issued FINAL only on an
        # affirmative, documented confirmation that the insurer IS this format's -- acknowledging the
        # conflict as unresolved, or confirming another insurer, never is
        from backend.rag.report_contract import diagnostic as _dg
        if _fsr_insurer:
            _bm["insurer"] = {k: _fsr_insurer.get(k) for k in ("status", "readings", "conflicts")}
        _ins_bl = _BFSR.insurer_release_blockers((_fsr_insurer or {}).get("conflicts") or [],
                                                 fields.get(CONFIRMATIONS_KEY))
        if _fsr_insurer.get("status") == "unknown":
            # Missing identity is not an affirmative match. Read this from the server's
            # evidence, so posting the template insurer into the Builder cannot issue it FINAL.
            _ins_bl.append({"code": "FSR_INSURER_UNCONFIRMED", "field": "Insurance Company",
                            "detail": "no case record or primary policy identifies the insurer - correct the "
                                      "case record or supply the primary policy before issuing FINAL"})
        if _ins_bl:
            _bm["release_blockers"] = list(_bm["release_blockers"]) + _ins_bl
        if req.finalize and _ins_bl:
            raise HTTPException(409, dict(_dg(
                "FSR_INSURER_UNRESOLVED", "PRE_RENDER",
                detail="the %s format is issued FINAL only for a policy confirmed as %s's: %s - the report can "
                       "be issued as a draft" % (_BFSR.TEMPLATE_ID, _BFSR.INSURER,
                                                           " | ".join(b["detail"] for b in _ins_bl)),
                confirmation_required=True), fsr_blockers=_ins_bl))
        # FINAL GATE (this format): a FINAL issue needs every red slot and the surveyor's assessment
        # conclusion complete -- refused before anything is written; a draft is issued with the open
        # entries recorded. The AKG stamp prints on every issue and never stands in for this gate.
        if req.finalize and _bm["release_blockers"]:
            from backend.rag.report_contract import diagnostic
            _bl = _bm["release_blockers"]
            raise HTTPException(409, dict(diagnostic(
                "FSR_FINAL_INCOMPLETE", "PRE_RENDER",
                detail="%d entr%s still open for a FINAL issue: %s%s - the report can be issued as a draft"
                       % (len(_bl), "y is" if len(_bl) == 1 else "ies are",
                          "; ".join(b["field"] for b in _bl[:12]), " ..." if len(_bl) > 12 else ""),
                confirmation_required=True), fsr_blockers=_bl))
        if not req.finalize and _bm["release_blockers"] and report["release"]["state"] == "DRAFT":
            report["release"]["state"] = "DRAFT_ASSESSMENT_INCOMPLETE"
        report["release"]["fsr_blockers"] = list(_bm["release_blockers"])
        report["release"]["seal_applied"] = bool(_bm["seal"])
        report["release"]["insurer_check"] = dict(_bm.get("insurer") or {})
        report["release"]["fsr_notes"] = list(_bm.get("notes") or [])
        report["release"]["narrative_consistency"] = list(_bm.get("consistency") or [])
        report["release"]["narrative_edit_review"] = _edit_review
    try:
        from backend.rag.fact_audit import evaluate_ledger, gate_summary
        _ledger = json.loads(report['raw_fields'].get('_canonical_fact_ledger') or '[]')
        report['quality']['fact_gate'] = gate_summary(evaluate_ledger(
            _ledger, report['raw_fields'], 'PRE_RENDER',
            dispositions=json.loads(report['raw_fields'].get('_fact_dispositions') or '[]')))
    except Exception as _fg:                       # telemetry never blocks the report
        report['quality']['fact_gate'] = {'stage': 'PRE_RENDER', 'error': type(_fg).__name__}
    reports_dir = os.getenv("REPORTS_DIR","./storage/generated_reports")
    if not os.path.isabs(reports_dir): reports_dir = os.path.join(PROJECT_ROOT, reports_dir)
    os.makedirs(reports_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + '_' + uuid.uuid4().hex[:8]
    # session_id arrives in the request body; a raw join makes the snapshot
    # filename a path. Same sanitizer the upload folder uses, so the snapshot
    # name still matches the case folder it belongs to.
    from backend.rag.ingestion import sanitize_id as _sid_snap
    jpath = os.path.join(reports_dir,
                         f"report_{_sid_snap(req.session_id)}_{ts}.json")
    # P12: the mutable current pointer (FSR.json/ILA.json) names the immutable
    # snapshot it came from, so a regenerated report is traceable to the version
    # it replaced.
    report["snapshot"] = os.path.basename(jpath)
    from backend.rag.atomic_state import write_json
    write_json(jpath, report)

    # v23-final-v5: Save extracted fields to cross-report-type cache
    # Keyed by ref_no — next time user generates the OTHER report type (FSR↔ILA),
    # common fields will be loaded from this cache instead of re-extracted.
    try:
        from backend.rag.field_cache import save_fields as _fc_save
        from backend.rag.ingestion import inventory_digest
        _ref = fields.get("ref_no", "") or report.get("ref_no", "")
        _inv = prefetch.get("evidence_inventory")
        if _ref:
            # with the evidence these fields were derived from: a later prefetch reuses
            # them only while the case holds the same documents
            _fc_save(_ref, req.report_type, fields, prov,
                     evidence_digest=inventory_digest(_inv) if isinstance(_inv, dict) else "")
    except Exception as _e:
        log.debug("Field cache save skipped: %s", _e)

    # Auto-save / update the per-workspace report JSON (FSR.json or ILA.json).
    # Runs on generate AND on the pdf/docx routes (both call this), so the
    # first AI download writes it and every later regenerate updates the same
    # file in place — keyed by case + report type.
    _ws_path = _save_workspace_report(req, report, fields, prov)

    return {"report":report,"saved_to":jpath,"workspace_saved_to":_ws_path}


# ── PDF Renderer ──────────────────────────────────────────────────────────────

# Section 10 photographs: ONE grid shape for both renderers — 2 columns x 2
# rows per page-block, every cell the same size, each photo scaled to fit
# inside its cell (contain), never stretched. A block may break between its
# two rows so the page below a short block is not left empty.
PHOTO_GRID_COLS = 2
PHOTO_GRID_ROWS = 2
PHOTO_CELL_H_MM = 80


def _fire_photo_findings(photo_paths) -> List[Dict[str, Any]]:
    """The appendix photographs' conservative checks (photo_check): exact duplicates, near-
    identical frames, damaged image files -- release items, nothing removed."""
    try:
        from backend.rag import photo_check as _PC
        from backend.rag.fire_evidence import severity as _sev, _RULES as _FR
    except Exception:
        return []
    out = []
    for f in _PC.check(_valid_photos(photo_paths)):
        out.append({"check": 15, "code": f["code"], "section": "photographs", "detail": f["detail"],
                    "severity": _sev(f["code"], "photographs"),
                    "category": (_FR.get(f["code"]) or ("", "Photographs"))[1],
                    "action": (_FR.get(f["code"]) or ("", "", "Review the photographs."))[2],
                    "text": "", "values": f["files"], "evidence": [],
                    "scope": "photos:" + ",".join(str(x) for x in f["photos"])})
    return out


def _valid_photos(photo_paths):
    """The photos that actually exist on disk, in the order given.

    One choke point: the section-band gate and both renderers must agree, or a
    list of stale paths prints a PHOTOGRAPHS header with nothing under it.
    """
    return [p for p in (photo_paths or []) if p and os.path.exists(p)]


def _photo_ratio(path):
    """width/height of an image; 4:3 when PIL or the file cannot tell us."""
    try:
        from PIL import Image as PILImage
        with PILImage.open(path) as im:
            w, h = im.size
        return (w / h) if h else 1.333
    except Exception:
        return 1.333


# ── Fire ILA photographs: the page-1 photograph frame and the end 2 x 2 grid ──
# Pages 2+ are A4 portrait (297 mm) under a 26 mm top margin (the running header) and the
# report's bottom margin ("Page X of Y" sits in it): a page body of 259 mm in Word (the
# ReportLab frame is 261 mm). A photo page is ONE 2 x 2 table of four EQUAL slots in BOTH
# renderers: half the content width wide, half of what the body leaves under the
# PHOTOGRAPHS heading (~16 mm) and a 5 mm safety margin high -- the largest grid that fits,
# the same on the heading's page and every later one. A grid never splits; the sign-off
# (~56 mm) joins the last grid only when it fits below it, else it opens the final page.
FIRE_LATER_TOP_MM = 26
FIRE_PHOTO_BODY_MM = 297 - FIRE_LATER_TOP_MM - 10 * REPORT_MARGIN_CM
FIRE_PHOTO_HEAD_MM = 16
FIRE_SIGNOFF_MM = 56
FIRE_PHOTO_ROW_MM = (FIRE_PHOTO_BODY_MM - FIRE_PHOTO_HEAD_MM - 5) // 2    # 119 mm
FIRE_PHOTO_PAD_MM = 3                 # whitespace kept around a photo inside its slot
FIRE_P1_PHOTO_MIN_MM = 40             # a page-1 frame lower than this is not printed
FIRE_P1_SAFETY_MM = 6                 # DOCX: margin under Word's own page-1 layout


def fire_signoff_with_grid(n_photos: int) -> bool:
    """Does the sign-off fit on the last photo page, below its grid of `n_photos`
    (a one-row grid: yes; a full 2 x 2 grid: no)? Legacy geometry helper;
    current renderers place the sign-off before the photograph appendix."""
    rows = (n_photos + 1) // 2
    return rows * FIRE_PHOTO_ROW_MM + FIRE_SIGNOFF_MM + FIRE_PHOTO_HEAD_MM <= FIRE_PHOTO_BODY_MM


_WORD_LINE_EM: List[float] = []


def _word_line_mm(size_pt: float) -> float:
    """Word's height (mm) of one line of the report font at `size_pt` under the report's
    line spacing: REPORT_LINE_SPACING x the font's own single line (the larger of the
    hhea and OS/2 win ascent + descent + gap over unitsPerEm; measured 6.8 mm at 11 pt
    for the AKG font)."""
    if not _WORD_LINE_EM:
        em = 1.17
        try:
            import struct
            for root in (r"C:\Windows\Fonts", os.path.join(PROJECT_ROOT, "storage", "fonts")):
                path = os.path.join(root, REPORT_FONT_FILES[0])
                if os.path.exists(path):
                    with open(path, "rb") as fh:
                        data = fh.read()
                    tab = {data[12 + 16 * i:16 + 16 * i]: struct.unpack(">I", data[20 + 16 * i:24 + 16 * i])[0]
                           for i in range(struct.unpack(">H", data[4:6])[0])}
                    upm = struct.unpack(">H", data[tab[b"head"] + 18:tab[b"head"] + 20])[0]
                    asc, desc, gap = struct.unpack(">hhh", data[tab[b"hhea"] + 4:tab[b"hhea"] + 10])
                    wa, wd = struct.unpack(">HH", data[tab[b"OS/2"] + 74:tab[b"OS/2"] + 78])
                    em = max(asc - desc + gap, wa + wd) / upm
                    break
        except Exception:
            pass
        _WORD_LINE_EM.append(em)
    return size_pt * REPORT_LINE_SPACING * _WORD_LINE_EM[0] * 25.4 / 72


def _text_lines(text: str, width_mm: float, size_pt: float = REPORT_FONT_PT, bold: bool = False) -> int:
    """Lines `text` takes at `width_mm` in the report font (greedy word wrap on the
    font's own advance widths -- the wrap Word makes of the same text)."""
    from reportlab.pdfbase import pdfmetrics
    bf, nf = _register_report_font()
    font, w_pt, n = (bf if bold else nf), width_mm * 72 / 25.4, 0
    for para in str(text or "").split("\n"):
        line, n = "", n + 1
        for word in para.split():
            cand = (line + " " + word).strip()
            if line and pdfmetrics.stringWidth(cand, font, size_pt) > w_pt:
                n, line = n + 1, word
            else:
                line = cand
    return max(n, 1)


def _upright_photo(path: str) -> str:
    """`path` itself, or a cached copy turned upright when the JPEG carries an EXIF
    orientation: both renderers read raw pixel sizes, and a phone's portrait photo
    stored sideways would otherwise print sideways (and fit as a landscape)."""
    try:
        from PIL import Image as PILImage, ImageOps
        with PILImage.open(path) as im:
            if int(im.getexif().get(0x0112, 1) or 1) == 1:
                return path
            import hashlib
            import tempfile
            out = os.path.join(tempfile.gettempdir(), "akg_upright_photos",
                               hashlib.sha1(open(path, "rb").read()).hexdigest() + ".jpg")
            if not os.path.exists(out):
                os.makedirs(os.path.dirname(out), exist_ok=True)
                ImageOps.exif_transpose(im).convert("RGB").save(out, "JPEG", quality=92)
            return out
    except Exception:
        return path


def _contain(path: str, box_w: float, box_h: float) -> Tuple[float, float]:
    """(w, h) of the photo scaled to fit INSIDE box_w x box_h, aspect kept (never
    stretched, never cropped); the same units as the box."""
    r = _photo_ratio(path)
    w, h = box_w, box_w / r
    if h > box_h:
        h, w = box_h, box_h * r
    return w, h


def fire_photo_plan(report: dict, model: Optional[dict]) -> Tuple[str, List[str]]:
    """(page-1 photograph, end-grid photographs) of a Fire ILA, in print order, upright:
    the page-1 photo is the one the surveyor chose for page 1 (it prints there only,
    never again in the grid); every other existing report photo fills the grid."""
    photos = _valid_photos((report or {}).get("photo_paths"))
    p1 = str(((model or {}).get("page1") or {}).get("photo") or "")
    p1 = p1 if p1 in photos else ""
    return (_upright_photo(p1) if p1 else ""), [_upright_photo(p) for p in photos if p != p1]


def _render_photos_pdf(elems, photo_paths, page_width_pts):
    """2 x 2 grid of equal cells; each photo contain-fitted inside its cell.

    page_width_pts is already in ReportLab points (e.g. 186*mm) — do not
    multiply by mm again.
    """
    from reportlab.platypus import Image, Table, TableStyle, Spacer
    from reportlab.lib.units import mm
    from reportlab.lib import colors

    valid = _valid_photos(photo_paths)
    if not valid:
        return

    cell_w = page_width_pts / PHOTO_GRID_COLS
    cell_h = PHOTO_CELL_H_MM * mm
    pad = 3 * mm
    per_block = PHOTO_GRID_COLS * PHOTO_GRID_ROWS

    def _cell(path):
        ratio = _photo_ratio(path)
        img_w = cell_w - 2 * pad
        img_h = img_w / ratio
        if img_h > cell_h - 2 * pad:          # contain-fit, aspect kept
            img_h = cell_h - 2 * pad
            img_w = img_h * ratio
        try:
            img = Image(path, width=img_w, height=img_h)
            img.hAlign = "CENTER"
            return img
        except Exception:
            return ""

    for b in range(0, len(valid), per_block):
        block = valid[b:b + per_block]
        rows = []
        for r in range(0, len(block), PHOTO_GRID_COLS):
            cells = [_cell(p) for p in block[r:r + PHOTO_GRID_COLS]]
            while len(cells) < PHOTO_GRID_COLS:
                cells.append("")          # keep the grid square on a short row
            rows.append(cells)
        t = Table(rows,
                  colWidths=[cell_w] * PHOTO_GRID_COLS,
                  rowHeights=[cell_h] * len(rows),
                  splitByRow=1)
        t.setStyle(TableStyle([
            ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
            ("ALIGN",  (0,0), (-1,-1), "CENTER"),
            ("TOPPADDING",    (0,0), (-1,-1), 3),
            ("BOTTOMPADDING", (0,0), (-1,-1), 3),
            ("LEFTPADDING",   (0,0), (-1,-1), 2),
            ("RIGHTPADDING",  (0,0), (-1,-1), 2),
            ("GRID", (0,0), (-1,-1), 0.5, colors.Color(0.8,0.8,0.8)),
        ]))
        elems.append(t)
        elems.append(Spacer(1, 3*mm))


def _items_table_pdf(tbl: Dict[str, Any], width: float, val_style, label: str = "",
                     keep_groups: bool = False):
    """The AFFECTED ITEMS table as ONE full-width ReportLab Table, shared by the
    Fire and the Engineering PDF: an optional label row, the column header
    (repeated on every page the table continues on), one row per item (a group
    heading spans the row), cells wrapped, never justified, never clipped; the
    table splits only between rows and never changes its widths when it grows."""
    from reportlab.platypus import Paragraph, Table, TableStyle
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib import colors
    from backend.rag.affected_items import align_of
    brd = colors.HexColor("#94a3b8")
    al = {"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT}
    st = {a: ParagraphStyle(f"_ait_{a}", parent=val_style, alignment=v) for a, v in al.items()}
    hd = st                       # headers bold through <b>

    def esc(s):
        return _dev_font_wrap(_si_esc(_annex_apply(str(s or ""))))
    cols, cw = tbl["columns"], [width * f for f in tbl["widths"]]
    data, cmds, n_head = [], [], 1
    if label:
        data.append([Paragraph(f"<b>{esc(label)}</b>", hd["center"])] + [""] * (len(cols) - 1))
        cmds += [("SPAN", (0, 0), (-1, 0))]
        n_head = 2
    data.append([Paragraph(f"<b>{esc(h)}</b>", hd["center" if c in ("sno", "quantity") else "left"])
                 for h, c in zip(tbl["headers"], cols)])
    cmds += [("BACKGROUND", (0, n_head - 1), (-1, n_head - 1), colors.HexColor("#e8eef5"))]
    for b in tbl["body"]:
        i = len(data)
        if "group" in b:
            data.append([Paragraph(f"<b><i>{esc(b['group'])}</i></b>", st["left"])]
                        + [""] * (len(cols) - 1))
            cmds += [("SPAN", (0, i), (-1, i)),
                     ("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f8fafc"))]
            if keep_groups:
                # (Fire ILA) a group heading never ends a page apart from its first item
                cmds += [("NOSPLIT", (0, i), (-1, i + 1))]
            continue
        data.append([Paragraph(esc(v), st[align_of(c, v)]) for c, v in zip(cols, b["cells"])])
    t = Table(data, colWidths=cw, repeatRows=n_head, splitByRow=1, splitInRow=1)
    t.setStyle(TableStyle(cmds + [
        ("GRID", (0, 0), (-1, -1), 0.4, brd), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]))
    return t


def _no_stretch_paragraph_class():
    """A justified ReportLab Paragraph whose PAGE-SPLIT fragment never stretches a
    short last line across the measure. ReportLab justifies the last line of the
    first part of a split paragraph (_JustifyLast) and re-wraps that part from its
    own words only, so the line can come out short ("The loss appears to") and be
    spread over the full width. A last line using less than 70% of the measure is
    set ragged instead; nothing moves, no space is added, a full line stays justified."""
    from reportlab.platypus import Paragraph as _P

    class NoStretchParagraph(_P):
        def wrap(self, availWidth, availHeight):
            r = _P.wrap(self, availWidth, availHeight)
            if getattr(self, "_JustifyLast", False):
                bl = getattr(self, "blPara", None)
                lines = getattr(bl, "lines", None) or []
                if lines:
                    last = lines[-1]
                    extra = (last[0] if isinstance(last, tuple)
                             else getattr(last, "extraSpace", 0)) or 0
                    if extra > 0.3 * availWidth:
                        self._JustifyLast = False
            return r
    return NoStretchParagraph


def _fire_pdf_story(model, S, BF, NF, W, SEC, bullet_para, photo_paths, first_frame_h=None):
    """The Fire ILA as flowables, from compose_fire_ila's model.

    Called from inside _render_pdf with THAT renderer's styles, fonts and
    bullet mechanism, on THAT renderer's page templates — so the Fire ILA uses
    the same typography, first-page banner, footer, photo grid and sign-off as
    every other report. Page 1 is the identification page; every later section
    is a navy-headed bordered box in the Engineering section style."""
    from reportlab.platypus import (Paragraph, Spacer, Table, TableStyle, Image,
                                    CondPageBreak, NextPageTemplate, PageBreak)
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    Paragraph = _no_stretch_paragraph_class()        # a split never stretches a short line

    brd = colors.HexColor("#94a3b8")
    COL1 = 62 * mm

    def t(s):
        # A value left for the surveyor prints RED wherever it appears.
        # A citation prints as its NUMBER ("(Annexure 2)"), never a file name.
        return FIRE_USER_FILL_RE.sub(lambda m: f'<font color="{FIRE_USER_FILL_HEX}">{m.group(0)}</font>',
                                     _dev_font_wrap(_si_esc(_annex_apply(str(s or "")))))

    st_title = ParagraphStyle("fz_title", parent=S["body"], fontName=BF,
                              fontSize=REPORT_FONT_PT + 2,
                              leading=(REPORT_FONT_PT + 2) * REPORT_LINE_SPACING,
                              alignment=TA_CENTER, textColor=SEC)
    st_c = ParagraphStyle("fz_c", parent=S["body"], alignment=TA_CENTER)
    st_r = ParagraphStyle("fz_r", parent=S["body"], alignment=TA_RIGHT)
    # Narrative bodies (paragraphs, bullet bodies, purview prose, the quoted statement)
    # are LEFT-aligned with a ragged right edge: full justification stretched the
    # spaces of a line holding a long token. Headings, titles, tables, amounts and
    # page furniture keep their own alignment.
    st_j = ParagraphStyle("fz_j", parent=S["body"], alignment=TA_LEFT)
    st_ob = ParagraphStyle("fz_ob", parent=S["obsb"], alignment=TA_LEFT)
    st_obb = ParagraphStyle("fz_obb", parent=S["obsb_bullet"], alignment=TA_LEFT)
    st_amt = ParagraphStyle("fz_amt", parent=S["val"], alignment=TA_RIGHT)
    st_sub = ParagraphStyle("fz_sub", parent=S["body"], leftIndent=9 * mm,
                            firstLineIndent=0, bulletIndent=0, bulletFontName=BF)
    st_sub_j = ParagraphStyle("fz_sub_j", parent=st_j, leftIndent=9 * mm)
    pad = [("VALIGN", (0, 0), (-1, -1), "TOP"),
           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
           ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
    E = []

    # ── Page 1: identification only; the rest of the page stays blank ────────
    p1 = model["page1"]
    E += [Spacer(1, 6 * mm),
          Paragraph(f"<b>{t(p1['title'])}</b>", st_title),
          Paragraph(f"<b>{t(p1['subtitle'])}</b>", st_title),
          Spacer(1, 8 * mm)]
    rt = Table([[Paragraph(f"<b>Ref. No. {t(p1['ref_no'])}</b>", S["body"]),
                 Paragraph(f"<b>{t(p1['date'])}</b>", st_r)]],
               colWidths=[W * 0.6, W * 0.4])
    rt.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                            ("TOPPADDING", (0, 0), (-1, -1), 0),
                            ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    E += [rt, Spacer(1, 6 * mm)]
    il = [t(x) for x in p1.get("insurer_lines") or []]
    if il:
        E.append(Paragraph(f"<b>{il[0]}{',' if len(il) > 1 else ''}</b>", S["body"]))
        E += [Paragraph(x, S["body"]) for x in il[1:]]
    E += [Spacer(1, 6 * mm),
          Paragraph(f"<b>INSURERS’ CLAIM NO. {t(p1['claim_no'])}</b>", st_c),
          Spacer(1, 3 * mm)]
    bx = Table([[Paragraph(f"<b>{t(a)}</b>", S["lbl"]),
                 Paragraph("<br/>".join(t(x) for x in str(b).split("\n") if x.strip()),
                           S["val"])] for a, b in p1["box"]],
               colWidths=[70 * mm, W - 70 * mm])
    bx.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, brd)] + pad))
    E.append(bx)
    from reportlab.platypus import Flowable, KeepTogether
    p1_photo, photos = fire_photo_plan({"photo_paths": photo_paths}, model)

    class _P1PhotoBox(Flowable):
        """The page-1 photograph FRAME: ONE bordered table cell under the POLICY TYPE &
        NO. box, as high as page 1 has room left (measured at layout time, so it can
        never push anything to page 2), holding the surveyor's chosen photograph
        contain-fitted and centred -- or nothing (the frame stays empty). No room ->
        nothing printed."""

        def __init__(self, path):
            Flowable.__init__(self)
            self.path, self._t, self.gap = path, None, 0.5 * mm

        def wrap(self, aw, ah):
            h = min(ah - self.gap - 1, W * 0.75)
            self._t = None
            if h < FIRE_P1_PHOTO_MIN_MM * mm:
                log.warning("page-1 photograph frame not printed: %.0f mm left on page 1", h / mm)
                return aw, 0
            img = ""
            if self.path:
                pd = FIRE_PHOTO_PAD_MM * mm
                iw, ih = _contain(self.path, W - 2 * pd, h - 2 * pd)
                try:
                    img = Image(self.path, width=iw, height=ih)
                except Exception:
                    img = ""              # an unreadable file: the frame stays empty (DOCX alike)
            self._t = Table([[img]], colWidths=[W], rowHeights=[h])
            self._t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, brd),
                                         ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                         ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
                                        + [(k, (0, 0), (-1, -1), 0) for k in (
                                            "LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING")]))
            return aw, self._t.wrap(aw, ah)[1] + self.gap

        def draw(self):
            if self._t:
                self._t.drawOn(self.canv, 0, 0)

        def split(self, aw, ah):
            return []

    # page 1 too full for a useful frame (the frame sizes itself to what is left at
    # layout time): no frame, and a chosen photograph prints first in the grid, never lost
    used = sum(f.wrap(W, 10 ** 6)[1] + f.getSpaceBefore() + f.getSpaceAfter() for f in E)
    if first_frame_h and first_frame_h - used < (FIRE_P1_PHOTO_MIN_MM + 2) * mm:
        if p1_photo:
            photos.insert(0, p1_photo)
    else:
        E.append(_P1PhotoBox(p1_photo))
    E += [NextPageTemplate("Later"), PageBreak()]

    # ── Pages 2+ ─────────────────────────────────────────────────────────────
    # A value in the two-column tables is never justified: a narrow cell holding an
    # address or one clause stretched its words into wide gaps ('A/C No-   508/2,
    # At-Ara   Buxar ...'). Body prose sections stay justified (the approved style).
    st_vb = ParagraphStyle("fz_vb", parent=S["val_just_bullet"], alignment=TA_LEFT)

    def _value_cell(v, bold_first=False):
        lines = [ln.strip() for ln in str(v or "").split("\n") if ln.strip()]
        if sum(1 for ln in lines if _is_marker_line(ln)) >= 1 and len(lines) > 1:
            # one Paragraph per line, markers hanging (the Engineering mechanism)
            sub = Table([[bullet_para(t(ln), st_vb, S["val"])]
                         for ln in lines], colWidths=[W - COL1 - 8],
                        splitByRow=1, splitInRow=1)
            sub.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")] + [
                (k, (0, 0), (-1, -1), 0) for k in
                ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING")]
                + [("BOTTOMPADDING", (0, 0), (-1, -1), 1)]))
            return sub
        html = [t(ln) for ln in lines]
        if bold_first and html:
            html[0] = f"<b>{html[0]}</b>"
        return Paragraph("<br/>".join(html), S["val"])

    def _si_table(tbl):
        cw = W - COL1 - 8
        data = [[Paragraph(f"<b>{t(h)}</b>", S["val"]) for h in tbl["header"]]]
        for desc, amt, nested in tbl["rows"]:
            data.append([Paragraph(("&nbsp;" * 4 if nested else "") + t(desc), S["val"]),
                         Paragraph(t(amt), st_amt)])
        if tbl.get("total"):
            data.append([Paragraph("<b>Total</b>", S["val"]),
                         Paragraph(f"<b>{t(tbl['total'])}</b>", st_amt)])
        tt = Table(data, colWidths=[cw * 0.62, cw * 0.38])
        tt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, brd),
                                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5"))]
                               + pad))
        return tt

    class _KeepPair(Flowable):
        """Two flowables drawn as one row, split only INSIDE the second: a
        subsection title / "Quote" never ends a page without the first lines
        of what it introduces; when none fit, the pair moves on together."""

        def __init__(self, a, b):
            Flowable.__init__(self)
            self.a, self.b, self.gap = a, b, 6        # the 3 + 3 pt row padding

        def wrap(self, aw, ah):
            self._ha = self.a.wrap(aw, ah)[1]
            self._hb = self.b.wrap(aw, ah)[1]
            self.width, self.height = aw, self._ha + self.gap + self._hb
            return self.width, self.height

        def draw(self):
            self.a.drawOn(self.canv, 0, self._hb + self.gap)
            self.b.drawOn(self.canv, 0, 0)

        def split(self, aw, ah):
            self.wrap(aw, ah)
            parts = self.b.split(aw, ah - self._ha - self.gap)
            return [_KeepPair(self.a, parts[0])] + parts[1:] if len(parts) > 1 else []

    def _band(title, flows, keep_with_next=(), room=24 * mm):
        """Navy heading + one row per flowable; a row may split inside itself
        (splitInRow), so the band starts in whatever space the page has left and
        one paragraph longer than a page still flows. The heading is never alone
        at a page foot: the band starts on this page only when there is room
        for the heading plus the first row's first two lines (and the title
        of a _KeepPair), at least `room`. A table row index in keep_with_next
        shares ONE row with the row below it as a _KeepPair -- never a NOSPLIT:
        ReportLab's in-row split ignores NOSPLIT and cut the row above it
        instead (an orphaned "Quote"), or moved the whole band to the next page."""
        rows, j = [[Paragraph(t(title), S["sech"])]], 0
        while j < len(flows):
            if j + 1 in keep_with_next and j + 1 < len(flows):
                rows.append([[_KeepPair(flows[j], flows[j + 1])]])
                j += 2
            else:
                rows.append([flows[j]])
                j += 1
        tb = Table(rows, colWidths=[W], splitByRow=1, splitInRow=1, repeatRows=0)
        tb.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (0, 0), SEC), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 1), (0, -1), 8), ("RIGHTPADDING", (0, 1), (0, -1), 8),
            ("BOX", (0, 0), (-1, -1), 0.5, brd), ("LINEBELOW", (0, 0), (0, 0), 0.5, brd)]))
        need = rows[0][0].wrap(W - 12, 10000)[1] + 6
        if len(rows) > 1:
            f = rows[1][0][0] if isinstance(rows[1][0], list) else rows[1][0]
            if isinstance(f, _KeepPair):
                need += f.a.wrap(W - 16, 10000)[1] + f.gap
                f = f.b
            need += 2 * getattr(getattr(f, "style", None), "leading", 14) + 6
        return [CondPageBreak(max(room, need)), tb]

    def _value_chunks(v, cap=10):
        """A long multi-line value as several table ROWS (ReportLab breaks a table
        only between rows -- one 1,500-point AFFECTED ITEMS row could never fit a
        page). Chunks start at the source's own group headings and hold at most
        `cap` lines; a short value stays one row. The text is unchanged."""
        lines = [ln for ln in str(v or "").split("\n") if ln.strip()]
        if len(lines) <= cap:
            return [str(v or "")]
        out, cur = [], []
        for ln in lines:
            heading = not _is_marker_line(ln.strip())
            if cur and (len(cur) >= cap or (heading and any(_is_marker_line(x.strip()) for x in cur))):
                out.append("\n".join(cur))
                cur = []
            cur.append(ln)
        if cur:
            out.append("\n".join(cur))
        return out

    def _two_col(rows, spans, ends, head):
        tb = Table(rows, colWidths=[COL1, W - COL1], splitByRow=1, repeatRows=0)
        # One field may span several rows: the rules are drawn per FIELD (below
        # its last row, and the label/value divider), so the cell reads as one.
        tb.setStyle(TableStyle(
            [("BOX", (0, 0), (-1, -1), 0.3, brd)]
            + ([("BACKGROUND", (0, 0), (-1, 0), SEC)] if head else [])
            + pad + [("SPAN", (0, i), (-1, i)) for i in spans]
            + [("LINEBELOW", (0, i), (-1, i), 0.3, brd) for i in spans + ends]
            + [("LINEAFTER", (0, i), (0, i), 0.3, brd)
               for i in range(len(rows)) if i not in spans]))
        return tb

    _last_start = 0
    for sec in model["sections"]:
        kind = sec["kind"]
        _last_start = len(E)                  # where the last section's flowables begin
        if kind == "table":
            rows = [[Paragraph(t(sec["title"]), S["sech"]), ""]]
            spans, head = [0], True
            if sec.get("intro"):
                spans.append(len(rows))
                rows.append([Paragraph(t(sec["intro"]), S["body"]), ""])
            ends = []                         # the last table row of each field
            parts = []                        # flowables, in order
            for r in sec["rows"]:
                if r.get("items_table"):
                    # AFFECTED ITEMS: the two-column table ends here, the items
                    # table takes the FULL width, the two columns resume below it
                    if rows:
                        parts.append(_two_col(rows, spans, ends, head))
                    lab = r["label"] if r["label"] != "AFFECTED ITEMS" else r["items_table"]["title"]
                    parts.append(_items_table_pdf(r["items_table"], W, S["val"], label=lab, keep_groups=True))
                    rows, spans, ends, head = [], [], [], False
                    continue
                lbl = Paragraph(f"<b>{t(r['label'])}</b>", S["lbl"])
                if r.get("table"):
                    rows.append([lbl, _si_table(r["table"])])
                else:
                    for ci, ch in enumerate(_value_chunks(r.get("value"))):
                        rows.append([lbl if ci == 0 else "",
                                     _value_cell(ch, r.get("bold_first") and ci == 0)])
                ends.append(len(rows) - 1)
            if rows:
                parts.append(_two_col(rows, spans, ends, head))
            E += [CondPageBreak(30 * mm)] + parts + [Spacer(1, 3 * mm)]
            continue
        if kind == "paras":
            # a line break is a paragraph of its own (the DOCX twin does the same);
            # a list line hangs its marker like every other list
            # a VERBATIM section (the surveyor's own typed text) keeps its blank lines
            flows = [Spacer(1, st_j.leading) if sec.get("verbatim") and not ln
                     else bullet_para(t(ln), st_obb, st_ob) if _is_marker_line(ln)
                     else Paragraph(t(ln), st_j)
                     for p in sec["paras"]
                     for ln in ([y.strip() for y in str(p).split("\n")] if sec.get("verbatim") else
                                ([y.strip() for y in str(p).split("\n") if y.strip()] or [""]))]
        elif kind == "bullets" and sec.get("numbered"):
            # numbered points, continuous across the visit headings (fire_ila_contract)
            heads, flows, keep = {int(a): b for a, b in sec.get("groups") or []}, [], []
            for i, x in enumerate(sec["items"]):
                if i in heads:
                    keep.append(len(flows) + 1)
                    flows.append(Paragraph(f"<b>{t(heads[i])}</b>", st_j))
                flows.append(bullet_para("%d. " % (i + 1) + t(x), st_obb, st_ob))
            E += _band(sec["title"], flows, keep_with_next=tuple(keep)) + [Spacer(1, 3 * mm)]
            continue
        elif kind == "bullets":
            flows = [bullet_para("• " + t(x), st_obb, st_ob)
                     for x in sec["items"]]
        elif kind == "statement":
            flows, keep = [], []
            for entry in _statement_presentation(sec):
                k, ln = entry["kind"], entry["text"]
                if k == "marker":
                    if ln == "Quote":
                        keep.append(len(flows) + 1)
                    flows.append(Paragraph(f"<b><i><u>{ln}</u></i></b>", S["body"]))
                elif k == "speaker":
                    keep.append(len(flows) + 1)
                    flows.append(Paragraph(f"<b>{t(ln)}</b>", S["body"]))
                elif k == "note":
                    flows.append(Paragraph(f'<b><font color="{FIRE_USER_FILL_HEX}">{t(ln)}</font></b>', S["body"]))
                else:
                    rendered = t(ln)
                    if k == "testimony" and any(b.get("representation") for b in _statement_blocks(sec)):
                        rendered = rendered.replace("\n", "<br/>")
                    flows.append(Paragraph(f"<i>{rendered}</i>" if k == "testimony" else rendered, st_j))
            # "Quote" never ends a page without the statement.
            E += _band(sec["title"], flows, keep_with_next=tuple(keep)) + [Spacer(1, 3 * mm)]
            continue
        else:                                                  # subsections
            flows, heads = [], []
            for sub in sec["subsections"]:
                heads.append(len(flows) + 1)          # table row of this title
                flows.append(Paragraph(f"<b>{t(sub['title'])}:</b>", st_sub,
                                       bulletText=sub["num"]))
                flows += [Paragraph(t(p), st_sub_j) for p in sub["paras"]]
            E += _band(sec["title"], flows, keep_with_next=heads) + [Spacer(1, 3 * mm)]
            continue
        # a BLANK section (its heading and one empty, editable line) never ends a page: it
        # starts here only with room for the next section's heading and first lines too
        blank = kind == "paras" and not any(str(p).strip() for p in sec["paras"])
        E += _band(sec["title"], flows, room=48 * mm if blank else 24 * mm) + [Spacer(1, 3 * mm)]

    # ── Photographs (2 x 2 per page) and the sign-off ────────────────────────
    stamp = _find_image(_STAMP_PATHS)
    sign = ParagraphStyle("fz_sign", parent=S["sign"], spaceBefore=0, spaceAfter=0)
    block = [Paragraph("<b>Issued Without Prejudice</b>", S["sign"]), Spacer(1, 3 * mm)]
    if stamp:
        try:
            _im = Image(stamp, width=30 * mm, height=24 * mm)
            _im.hAlign = "LEFT"
            block.append(_im)
        except Exception:
            pass
    block += [Spacer(1, 3 * mm), Paragraph("Authorized Signatory", sign), Spacer(1, 6 * mm),
              Paragraph("<b>For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT. LTD.</b>", sign)]

    def _grid(paths):
        """One page's photographs: a real 2 x 2 table of equal slots, each photo
        contain-fitted and centred in its own cell; a short last group keeps the
        slot geometry (its empty cell stays empty)."""
        sw, sh, pd = W / 2, FIRE_PHOTO_ROW_MM * mm, FIRE_PHOTO_PAD_MM * mm
        rows = []
        for r in range(0, len(paths), 2):
            cells = []
            for p in paths[r:r + 2]:
                iw, ih = _contain(p, sw - 2 * pd, sh - 2 * pd)
                try:
                    cells.append(Image(p, width=iw, height=ih))
                except Exception:
                    cells.append("")
            rows.append(cells + [""] * (2 - len(cells)))
        g = Table(rows, colWidths=[sw, sw], rowHeights=[sh] * len(rows))
        g.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, brd),
                               ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
                              + [(k, (0, 0), (-1, -1), 0) for k in (
                                  "LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING")]))
        return g

    class _TailTie(Flowable):
        """The last section's band and the sign-off: the band flows as usual, but its
        LAST row never leaves the sign-off -- when the two do not fit together the
        band is split so that row moves on with it, so a signature never opens a page
        on its own (the DOCX twin: keep-with-next on that row)."""

        def __init__(self, band, tail):
            Flowable.__init__(self)
            self.band, self.tail = band, tail

        def wrap(self, aw, ah):
            self._hb = self.band.wrap(aw, ah)[1]
            self._hs = [f.wrap(aw, 10000)[1] for f in self.tail]
            self.width, self.height = aw, self._hb + sum(self._hs)
            return self.width, self.height

        def draw(self):
            y = sum(self._hs)
            self.band.drawOn(self.canv, 0, y)
            for f, h in zip(self.tail, self._hs):
                y -= h
                f.drawOn(self.canv, 0, y)

        def split(self, aw, ah):
            self.wrap(aw, ah)
            last = (getattr(self.band, "_rowHeights", None) or [0])[-1]
            # every row above the last fits here exactly (+0.5 pt rounding) -- a height a
            # point short split the row above the last instead and left the heading alone
            parts = self.band.split(aw, min(ah, self._hb - last + 0.5))
            if len(parts) < 2 or len(getattr(parts[0], "_cellvalues", ())) < 2:
                return []                   # a heading never stays alone at a page foot
            return [parts[0], KeepTogether([parts[1]] + list(self.tail))]

    # The sign-off follows the DECLARATION, before any photograph appendix.
    # Its closing row travels with it -- never a signature-only final page.
    tail = E[_last_start:]
    band = next((f for f in tail if isinstance(f, Table)), None)
    if band is not None:
        del E[_last_start:]
        E += [f for f in tail if isinstance(f, CondPageBreak)] + [
            _TailTie(band, [Spacer(1, 8 * mm)] + block)]
    else:
        E.append(KeepTogether(block))
    groups = [photos[i:i + 4] for i in range(0, len(photos), 4)]
    for gi, g in enumerate(groups):
        head = _band(_PHOTO_TITLE, [])[-1] if gi == 0 else None
        unit = ([head, Spacer(1, 3 * mm)] if head else []) + [_grid(g)]
        E.append(KeepTogether(unit))
    return E


def fire_survey_acts(raw: dict, report: dict, physical: bool, nonphysical: bool) -> str:
    """The preamble's second paragraph: what WE did during the survey, as evidenced.
    A written statement is NOT one of these acts: a statement supplied to us is not
    a statement we recorded, and the STATEMENT OF EYEWITNESS section introduces it
    with its own maker and date. The surveyor's own acts of the approved format
    follow the kind of loss: photographs for physical damage, the documents
    reviewed for a loss with no physical damage, and the required documents."""
    acts = []
    if physical and _valid_photos(report.get("photo_paths")):
        # only when the report carries photographs: a template never establishes
        # that any were taken
        acts.append("took photographs evidencing the damage")
    if nonphysical:
        acts.append("reviewed the documents made available in support of the reported loss")
    if _json_list_value(raw.get("documents_requested")):
        # only when the survey record lists documents requested from the insured
        acts.append("explained the list of required documents")
    if not acts:
        return ""                      # nothing evidenced: no paragraph
    body = acts[0] if len(acts) == 1 else ", ".join(acts[:-1]) + " and " + acts[-1]
    return f"During the survey, we {body}."


def _json_list_value(v) -> list:
    """A recorded list value (JSON list, bullet lines or a plain list), items stripped."""
    from backend.rag.narrative_guard import _json_list
    return [str(x).strip() for x in _json_list(v) if str(x).strip()]


def _write_fire_provenance_json(report: dict, model: dict, out_path: str) -> str:
    """The Fire ILA's field-level provenance, next to the rendered file. A
    debug record for the surveyor/developer - never printed in the report."""
    try:
        p = os.path.splitext(out_path)[0] + "_provenance.json"
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"profile": "fire_ila",
                       "case": (report.get("raw_fields") or {}).get("ref_no", ""),
                       "fields": model.get("provenance", []),
                       "source_map": model.get("source_map", [])},
                      f, ensure_ascii=False, indent=2)
        return p
    except Exception as e:
        log.warning("Fire provenance JSON not written: %s", e)
        return ""


def _nested_sum_marker_src():
    """Source of the PDF Sum Insured table builder — used by the guards to
    assert the split-continuation header without rendering a report."""
    import inspect
    return inspect.getsource(_render_pdf)


def _stamp_page_numbers(pdf_path, first_page_y_mm=28.0, later_y_mm=6.0):
    """2-pass "Page X of Y" overlay on a built PDF. `first_page_y_mm=None`
    leaves page 1 unnumbered (the Fire ILA's first page carries none)."""
    try:
        import io
        from reportlab.pdfgen import canvas as pdf_canvas
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.lib import colors
        from PyPDF2 import PdfReader, PdfWriter

        reader = PdfReader(pdf_path)
        total = len(reader.pages)
        writer = PdfWriter()
        for i, page in enumerate(reader.pages):
            y = first_page_y_mm if i == 0 else later_y_mm
            if y is not None:
                packet = io.BytesIO()
                c = pdf_canvas.Canvas(packet, pagesize=A4)
                c.setFont(_register_report_font()[1], 9)
                c.setFillColor(colors.HexColor("#1B3A5C"))
                c.drawCentredString(float(A4[0]) / 2, y * mm,
                                    f"Page {i + 1} of {total}")
                c.save()
                packet.seek(0)
                page.merge_page(PdfReader(packet).pages[0])
            writer.add_page(page)
        with open(pdf_path, "wb") as f:
            writer.write(f)
    except ImportError:
        pass  # PyPDF2 not installed — page numbers stay as "Page X"
    except Exception as e:
        log.warning("Page numbering 2-pass failed: %s", e)


def _isolated_render(fn):
    """Render a private copy; context-local helpers cannot mix simultaneous cases."""
    @wraps(fn)
    def wrapped(report, session_id):
        import copy
        tokens = [(v, v.set(default)) for v, default in
                  ((_ANNEX_NB, None), (_INSURED_NAME, ''), (_STYLE_KEEP, ()), (_V2_KEEP_EMPTY, False))]
        try:
            return fn(copy.deepcopy(report), session_id)
        finally:
            for variable, token in reversed(tokens):
                variable.reset(token)
    return wrapped


@_isolated_render
def _render_pdf(report: Dict, session_id: str) -> str:
    _ANNEX_NB.set(_AnnexNumberer(_annex_known_files(report)))
    if not report.get('canonical_snapshot'):
        _canonical_party_fields(report)
        _revalidate_location(report)
        _reconcile_report_measurements(report)
    _set_insured_name(report)
    # Fire ILA: same document template, fonts, banners, photo grid and sign-off;
    # its own story (compose_fire_ila) and its own running header.
    _fire = _is_fire_ila(report.get("department"), report.get("report_type"))
    _fire_model = (report.get('fire_ila') if report.get('canonical_snapshot') else compose_fire_ila(report)) if _fire else None
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable, Image, CondPageBreak, KeepTogether, PageBreak
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT

    reports_dir = os.getenv("REPORTS_DIR","./storage/generated_reports")
    if not os.path.isabs(reports_dir): reports_dir = os.path.join(PROJECT_ROOT, reports_dir)
    os.makedirs(reports_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    # Build filename: AKG_{ILA|FSR}_{FY}_{case5}  e.g. AKG_FSR_26-27_00464
    def _ref_to_filename(report_data):
        ref   = _case_ref(report_data)
        rtype = report_data.get("report_type", "ILA").upper()
        # AKG/DL/26-27/00464 or AKG/25-26/00050
        m = re.search(r"(\d{2}-\d{2})[/\\](\d{3,6})", str(ref))
        if m:
            fy   = m.group(1)           # e.g. 26-27
            case = m.group(2).zfill(5)  # e.g. 00464
            return f"AKG_{rtype}_{fy}_{case}"
        import hashlib
        return f"AKG_{rtype}_{ts}_{hashlib.sha256(session_id.encode()).hexdigest()[:12]}"

    # Each download owns its file. Concurrent revisions may have the same
    # human-facing filename, but must never overwrite one another's bytes.
    output_dir = os.path.join(reports_dir, uuid.uuid4().hex)
    os.makedirs(output_dir, exist_ok=True)
    pdf_path = os.path.join(output_dir, f"{_ref_to_filename(report)}.pdf")
    if _is_fire_fsr(report.get("department"), report.get("report_type")):
        # the Bajaj General Fire FSR: its own template layout over its ONE saved model
        from backend.rag import fire_fsr as _BFSR, fire_fsr_render as _BFR
        _m = (report.get(_BFSR.MODEL_KEY) if report.get('canonical_snapshot') and report.get(_BFSR.MODEL_KEY)
              else _BFSR.compose(report))
        return _BFR.render_pdf(_m, pdf_path)

    from reportlab.platypus import BaseDocTemplate, PageTemplate, Frame
    from reportlab.lib.pagesizes import A4 as _A4

    _page_w, _page_h = _A4
    _M = REPORT_MARGIN_CM * 10 * mm          # equal margin on all 4 sides
    _left_m = _right_m = _top_m = _bot_m = _M

    # ── Full-bleed header/footer geometry (stretch across page width with a
    #    small ~2.5mm pad each side, per user requirement). The header banner is
    #    canvas-drawn on the FIRST page so it can extend past the content margin;
    #    the first-page content frame starts below it.
    _EDGE_PAD  = 0  # v3: header/footer stretched fully edge-to-edge, zero padding
    _hdr_img   = _trim_white_border(_find_image(_HEADER_PATHS))  # crop white border
    _hdr_w     = _page_w                                          # full page width
    # derive banner height from the (trimmed) image's true aspect so it fills the
    # full width with no white padding on any side.
    _hdr_h     = _hdr_w / 3.7          # fallback aspect
    if _hdr_img:
        try:
            from reportlab.lib.utils import ImageReader as _IRhdr
            _hiw, _hih = _IRhdr(_hdr_img).getSize()
            _hdr_h = _hdr_w * (_hih / _hiw)
        except Exception:
            pass
    if HEADER_BANNER_H_CM:
        _hdr_h = HEADER_BANNER_H_CM * 10 * mm

    # ── Page callback functions for header/footer ──────────────────────────
    _akg_ref_for_header = [None]   # mutable container to pass ref from content
    _akg_date_for_header = [None]  # mutable container to pass date from content
    _company_name = "AKG Insurance Surveyor & Loss Assessors Pvt. Ltd."

    _total_pages = [0]

    def _draw_bottom_border(canvas, y_pos, x_left=None, x_right=None):
        canvas.setStrokeColor(colors.HexColor("#D0D7DE"))
        canvas.setLineWidth(0.5)
        canvas.line(
            x_left if x_left is not None else _left_m,
            y_pos,
            x_right if x_right is not None else (_page_w - _right_m),
            y_pos,
        )

    # Resolve + trim the footer banner once (full-bleed, no white border).
    _footer_img = os.path.join(PROJECT_ROOT, "Footer.png")
    if not os.path.exists(_footer_img):
        _footer_img = os.path.join(PROJECT_ROOT, "Footer.jpeg")
    _footer_img = _trim_white_border(_footer_img) if os.path.exists(_footer_img) else None
    _footer_h = 12*mm
    if _footer_img:
        try:
            from reportlab.lib.utils import ImageReader as _IRft
            _fiw0, _fih0 = _IRft(_footer_img).getSize()
            _footer_h = _page_w * (_fih0 / _fiw0)   # true aspect, full bleed
        except Exception:
            pass
    if FOOTER_BANNER_H_CM:
        _footer_h = FOOTER_BANNER_H_CM * 10 * mm

    def _on_first_page(canvas, doc):
        """Page 1 ONLY: full-bleed header banner at the very top (no gap) and the
        full-bleed footer banner flush to the bottom (no gap)."""
        canvas.saveState()
        # Header banner — flush to top & both sides, full page width.
        if _hdr_img:
            try:
                canvas.drawImage(_hdr_img, 0, _page_h - _hdr_h,
                                 width=_hdr_w, height=_hdr_h,
                                 preserveAspectRatio=False, mask='auto')
            except Exception:
                pass
        # Footer banner — flush to bottom & both sides, full page width.
        if _footer_img:
            try:
                canvas.drawImage(_footer_img, 0, 0,
                                 width=_page_w, height=_footer_h,
                                 preserveAspectRatio=False, mask='auto')
            except Exception:
                pass
        canvas.restoreState()

    def _on_later_pages(canvas, doc):
        """Pages 2+ : running header that mirrors the reference sheet —
            row 1:  AKG logo (top-left)              |  company name (top-right, bold)
            ────────────────────────── rule ──────────────────────────
            row 2:  OUR REF No. <ref>  |  <page no.>  |  <date>
        Footer page number ("Page X of Y") is added by the 2-pass overlay."""
        canvas.saveState()
        _navy = colors.HexColor("#1B3A5C")
        # Row 1 — logo top-left
        logo_path = os.path.join(PROJECT_ROOT, "Logo AKG.jpeg")
        if os.path.exists(logo_path):
            try:
                lw, lh = 13*mm, 11*mm
                canvas.drawImage(logo_path, _left_m, _page_h - 4*mm - lh,
                                 width=lw, height=lh, preserveAspectRatio=True, mask="auto")
            except Exception:
                pass
        # Row 1 — company name top-right (bold)
        canvas.setFont(BF, REPORT_FONT_PT)
        canvas.setFillColor(_navy)
        canvas.drawRightString(_page_w - _right_m, _page_h - 8*mm, _company_name)
        # Row 2 — ref (left) | page number (center) | date (right) — ABOVE the rule
        ref_text  = _akg_ref_for_header[0] or "AKG/26-27/"
        date_text = _akg_date_for_header[0] or ""
        canvas.setFont(BF, REPORT_FONT_PT)
        canvas.setFillColor(colors.black)
        _row2_y = _page_h - 19.5*mm
        canvas.drawString(_left_m, _row2_y, f"OUR REF No. {ref_text}")
        canvas.drawCentredString(_page_w/2.0, _row2_y, str(doc.page))
        canvas.drawRightString(_page_w - _right_m, _row2_y, date_text)
        # Rule under BOTH rows — everything sits inside/above the header line
        canvas.setStrokeColor(colors.HexColor("#B0BAC4"))
        canvas.setLineWidth(0.6)
        _rule_y = _page_h - 22*mm
        canvas.line(_left_m, _rule_y, _page_w - _right_m, _rule_y)
        canvas.restoreState()

    def _on_later_pages_fire(canvas, doc):
        """Fire ILA pages 2+: the case ref (bold) top-left and the AKG logo
        top-right, as the Fire layout places them. "Page X of Y" at the foot
        comes from the 2-pass overlay."""
        canvas.saveState()
        logo_path = os.path.join(PROJECT_ROOT, "Logo AKG.jpeg")
        if os.path.exists(logo_path):
            try:
                lw, lh = 18*mm, 15*mm
                canvas.drawImage(logo_path, _page_w - _right_m - lw,
                                 _page_h - 4*mm - lh, width=lw, height=lh,
                                 preserveAspectRatio=True, mask="auto")
            except Exception:
                pass
        canvas.setFont(BF, REPORT_FONT_PT)
        canvas.setFillColor(colors.black)
        canvas.drawString(_left_m, _page_h - 12*mm, _fire_model["page1"]["ref_no"])
        canvas.restoreState()

    # Build frames.
    # Page 1 frame begins just below the full-bleed banner (no NextPageTemplate
    # switch has fired yet); pages 2+ begin below the running text header (~24mm).
    _first_top = (_hdr_h + 2*mm) if _hdr_img else _top_m
    _later_top = 24*mm  # reserve room for the 2-row running header
    frame_first = Frame(_left_m, _bot_m + (_footer_h if _footer_img else 10*mm),
                        _page_w - _left_m - _right_m,
                        _page_h - _first_top - _bot_m - (_footer_h if _footer_img else 10*mm),
                        id='first', leftPadding=0, rightPadding=0)
    # Frame's default 6pt left/right padding pushed plain paragraphs 6pt in
    # while full-width tables (W = 186mm) were centred back out — that is why
    # "Ref:" sat 6pt left of "Insurer Claim No." / the addressee block.
    frame_later = Frame(_left_m, _bot_m, _page_w - _left_m - _right_m,
                        _page_h - _later_top - _bot_m, id='later',
                        leftPadding=0, rightPadding=0)

    doc = BaseDocTemplate(pdf_path, pagesize=A4,
        topMargin=_top_m, bottomMargin=_bot_m,
        leftMargin=_left_m, rightMargin=_right_m)
    doc.addPageTemplates([
        PageTemplate(id='First', frames=frame_first, onPage=_on_first_page),
        PageTemplate(id='Later', frames=frame_later,
                     onPage=_on_later_pages_fire if _fire else _on_later_pages),
    ])

    from reportlab.platypus import NextPageTemplate
    elems = []
    W = 186*mm  # usable width = 210 - 12 - 12
    SEC  = colors.HexColor("#010A3B")  # Dark blue matching Footer.png
    LBLU = colors.HexColor("#dbeafe")
    BF, NF = _register_report_font()
    COL1 = 62*mm
    COL2 = W - COL1

    NAVY = colors.HexColor("#010A3B")
    BLACK = colors.black
    def ps(n,**kw): return ParagraphStyle(n,**kw)
    S = {
        "h1":   ps("h1",  fontSize=12,fontName=BF,alignment=TA_CENTER,spaceAfter=1,textColor=BLACK),
        "h2":   ps("h2",  fontSize=10,fontName=NF,alignment=TA_CENTER,spaceAfter=1,textColor=BLACK),
        "h3":   ps("h3",  fontSize=9, fontName=NF,alignment=TA_CENTER,textColor=colors.HexColor("#444444"),spaceAfter=0),
        "tit":  ps("ti",  fontSize=13,fontName=BF,alignment=TA_CENTER,spaceAfter=2,textColor=BLACK),
        "ref":  ps("rf",  fontSize=10,fontName=BF,textColor=BLACK),
        "wop":  ps("wp",  fontSize=10,fontName=BF,alignment=TA_CENTER,textColor=BLACK),
        "dt":   ps("dt",  fontSize=10,fontName=BF,alignment=TA_RIGHT,textColor=BLACK),
        # Line spacing 1.0 (Word "single"): leading = fontSize * 1.2
        "body": ps("bo",  fontSize=10,fontName=NF,leading=12,textColor=BLACK),
        "sech": ps("sh",  fontSize=10,fontName=BF,textColor=colors.white,alignment=TA_CENTER),
        "lbl":  ps("lb",  fontSize=10,fontName=BF,leading=12,wordWrap="LTR",textColor=BLACK),
        "val":  ps("vl",  fontSize=10,fontName=NF,leading=12,wordWrap="LTR",textColor=BLACK),
        # v19: justified variant for bullet/paragraph fields — clean right edges.
        # Used by policy_excess and Section 2 Policy Particulars bullet fields
        # (clauses, warranties, conditions, exclusions, add-on covers).
        "val_just": ps("vlj", fontSize=10,fontName=NF,leading=12,
                        wordWrap="LTR",textColor=BLACK,alignment=TA_JUSTIFY,
                        rightIndent=4),
        # v23: bullet styles used with Paragraph(..., bulletText="•") — reportlab
        # draws the bullet at bulletIndent (0) and ALL text lines (first + wraps)
        # at leftIndent, so wraps align exactly under the first content char.
        "val_just_bullet": ps("vljb", fontSize=10,fontName=NF,leading=12,
                              wordWrap="LTR",textColor=BLACK,alignment=TA_JUSTIFY,
                              leftIndent=9, firstLineIndent=0, rightIndent=4),
        "obsh": ps("oh",  fontSize=10,fontName=BF,textColor=SEC,spaceBefore=2,spaceAfter=1),
        "obsb": ps("ob",  fontSize=10,fontName=NF,leading=12,spaceAfter=4,alignment=TA_JUSTIFY,
                   textColor=BLACK, rightIndent=4),
        # v23: bullet style for _bullet_para (bulletText mechanism, see above)
        "obsb_bullet": ps("obb", fontSize=10,fontName=NF,leading=12,spaceAfter=4,
                          alignment=TA_JUSTIFY,textColor=BLACK,
                          leftIndent=9, firstLineIndent=0, rightIndent=4),
        "ft":   ps("ft",  fontSize=8, fontName=NF,textColor=colors.HexColor("#555555"),alignment=TA_CENTER),
        "sign": ps("sg",  fontSize=10,fontName=NF,leading=12,textColor=BLACK),
        "nth":  ps("nh",  fontSize=9, fontName=BF,textColor=colors.white,leading=11),
        "ntl":  ps("nl",  fontSize=9, fontName=BF,leading=11,textColor=BLACK),
        "ntv":  ps("nv",  fontSize=9, fontName=NF,leading=11,wordWrap="LTR",textColor=BLACK),
        # v19: justified nested-table value for long description content
        "ntv_just": ps("nvj", fontSize=9, fontName=NF,leading=11,wordWrap="LTR",
                        textColor=BLACK,alignment=TA_JUSTIFY, rightIndent=4),
        # bullet variant of ntv_just — wraps align under the text, not the dot
        "ntv_bullet": ps("nvb", fontSize=9, fontName=NF,leading=11,wordWrap="LTR",
                        textColor=BLACK,alignment=TA_JUSTIFY, rightIndent=4,
                        leftIndent=8, firstLineIndent=0),
        "q":    ps("qp",  fontSize=9, fontName=NF,textColor=BLACK),
    }

    # Global typography: every style is REPORT_FONT_PT with 1.5 line spacing,
    # and paragraph gaps are uniform. Bold/normal face and per-style indents,
    # colours and alignment stay as defined above.
    _ila_tight = (report.get("report_type", "ILA") or "").upper() != "FSR"
    _lsp = REPORT_LINE_SPACING
    _psp = REPORT_PARA_SPACE_PT
    _body_pt = REPORT_FONT_PT
    for _st in S.values():
        _st.fontSize = _body_pt
        _st.leading  = _body_pt * _lsp
        # bulletText defaults to Helvetica in reportlab - keep the dot on-font
        _st.bulletFontName = NF
        _st.bulletFontSize = _body_pt
        if _st.spaceAfter:
            _st.spaceAfter = _psp

    _SUB_BULLET_STYLES = {}  # parent style name → derived child (◦) style

    def _bullet_para(line_html, bullet_style, plain_style=None):
        """v23: leading ➤/• becomes reportlab bulletText — bullet drawn at x=0,
        every text line (first + wraps) at leftIndent, so wraps align exactly
        under the first content character. Non-bullet lines use plain_style.
        Leading ◦ = child bullet: same mechanism, one indent level deeper
        (drawn as • — WinAnsi Times has no ◦ glyph)."""
        plain = re.sub(r"<[^>]+>", "", line_html or "").lstrip()
        if plain.startswith("◦"):
            body = re.sub(r"^((?:\s*<[^>]+>)*\s*)◦\s*", r"\1",
                          line_html, count=1)
            st = _SUB_BULLET_STYLES.get(bullet_style.name)
            if st is None:
                st = ParagraphStyle(bullet_style.name + "_sub",
                                    parent=bullet_style,
                                    leftIndent=bullet_style.leftIndent + 10,
                                    bulletIndent=bullet_style.leftIndent)
                _SUB_BULLET_STYLES[bullet_style.name] = st
            return Paragraph(body, st, bulletText="•")
        # NOTE the order: this branch must test the bullet GLYPHS, not the
        # general "is a list line" predicate. An ordered item satisfies that
        # predicate too, and taking this branch would draw a bullet while
        # leaving the number in the text body — "• 1. First point".
        if plain.startswith(_MARKER_GLYPHS):
            body = re.sub(r"^((?:\s*<[^>]+>)*\s*)[➤•]\s*", r"\1",
                          line_html, count=1)
            return Paragraph(body, bullet_style, bulletText="•")
        # An ORDERED item ("1.", "a)", "iv.") gets the SAME mechanism, with the
        # source's own marker as the bulletText: the number sits outside the
        # text body, so the first character and every wrapped line align. It
        # used to fall through to plain_style, where the number was part of the
        # paragraph text and wraps returned to the margin.
        _kind, _mk = _list_marker(line_html)
        if _kind == "ordered":
            body = re.sub(r"^((?:\s*<[^>]+>)*\s*)" + re.escape(_mk) + r"\s*",
                          r"\1", line_html, count=1)
            return Paragraph(body, bullet_style, bulletText=_mk)
        return Paragraph(line_html, plain_style or bullet_style)

    raw = report.get("raw_fields",{})
    issuer = report.get("issuer",{})

    if _fire:
        doc.build(_fire_pdf_story(_fire_model, S, BF, NF, W, SEC, _bullet_para,
                                  report.get("photo_paths", []),
                                  first_frame_h=frame_first._aH))
        # Page 1 carries no number in the Fire layout; pages 2+ "Page X of Y".
        _stamp_page_numbers(pdf_path, first_page_y_mm=None, later_y_mm=8.0)
        _write_fire_provenance_json(report, _fire_model, pdf_path)
        from backend.rag.render_fact_audit import audit_artifact
        audit_artifact(report, pdf_path)
        return pdf_path

    # ── Header ────────────────────────────────────────────────────────────────
    # Banner image is now canvas-drawn full-width on the first page (see
    # _on_first_page); only the TEXT fallback remains as a flowable.
    hi = _hdr_img
    if not hi:
        elems += [
            Paragraph(issuer.get("name","AKG INSURANCE SURVEYOR"), S["h1"]),
            Paragraph(f"({issuer.get('formerly','')})", S["h2"]),
            Paragraph("Certified ISO 9001:2015 Company", S["h2"]),
            Paragraph(issuer.get("address",""), S["h3"]),
            Paragraph(f"License No. {issuer.get('license','')} | CIN: {issuer.get('cin','')} | PAN: {issuer.get('pan','')} | GST: {issuer.get('gst','')} | E-mail: {issuer.get('email','')} | Tel: {issuer.get('tel','')}", S["h3"]),
            HRFlowable(width="100%",thickness=1,color=SEC), Spacer(1,2*mm),
        ]

    # ── Ref / WP / Date ───────────────────────────────────────────────────────
    _hdr_override = report.get("header_overrides") or {}
    raw["_header_overrides"] = _hdr_override  # make available to field renderers
    akg_ref = _case_ref(report, raw, "AKG/26-27/")
    _akg_ref_for_header[0] = akg_ref  # Store for later-page headers
    date    = _hdr_override.get("date")   or _gc(report.get("generated_at",datetime.now().strftime("%d-%m-%Y")))
    _akg_date_for_header[0] = date  # Store for later-page running header
    # v2: resolve header numbers up-front so the Insurer Claim No. can sit
    # directly under the Ref line (client format).
    pol_no = _gc(raw.get("policy_no",""))
    ins_claim = _gc(raw.get("insured_claim_no","Awaited"))
    hdr = raw.get("_header_overrides", {}) or {}
    # the insurers' claim number for THIS policy, by relationship (a surveyor's
    # selection wins; a conflict is never resolved silently)
    ins_cn, _cres = report_claim_no(raw, report.get("field_provenance") or {}, hdr)
    if hdr.get("policy_no"): pol_no = hdr["policy_no"]
    if hdr.get("insured_claim_no"): ins_claim = hdr["insured_claim_no"]
    if pol_no: raw["policy_no"] = pol_no
    raw["insurer_claim_no"] = ins_cn or (USER_FILL_PLACEHOLDER if _cres.get("status") == "conflict"
                                         else "Awaited")
    ins_cn = raw["insurer_claim_no"]
    if ins_claim: raw["insured_claim_no"] = ins_claim

    rt = Table([[Paragraph(f"<b>Ref: {akg_ref}</b>",S["ref"]),
                 Paragraph("<b>Without Prejudice</b>",S["wop"]),
                 Paragraph(f"<b>Date: {date}</b>",S["dt"])]],
                colWidths=[W/3, W/3, W/3])
    rt.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("TOPPADDING",(0,0),(-1,-1),0),
                            ("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0)]))
    elems += [rt]
    elems.append(Paragraph(
        f"<b>Insurer Claim No.:</b> {ins_cn if ins_cn else 'Awaited'}", S["ref"]))
    elems.append(Spacer(1,2*mm))

    # Insurer: first line = company name (bold), rest = address
    # Apply header override for insurer if user edited it
    ins_v = _addr_only(_strip_ms(_party_caps(_gc(
        _hdr_override.get("insurer", "") or raw.get("insurer", "")))))
    if ins_v:
        raw["insurer"] = ins_v  # sync back so Section 1 matches
        lines = [ln.strip() for ln in ins_v.split("\n") if ln.strip()]
        out_lines = lines[:1] + [wl for ln in lines[1:] for wl in _wrap_address_lines(ln)]
        for i, ln in enumerate(out_lines):
            style = S["body"]
            elems.append(Paragraph(f"<b>{ln}</b>" if i == 0 else ln, style))
    elems.append(Spacer(1,2*mm))

    # Title
    title_map = {"ILA":"IMMEDIATE LOSS ADVICE","FSR":"FINAL SURVEY REPORT"}
    elems.append(Paragraph(f"<b><u>{title_map.get(report.get('report_type','ILA'),'IMMEDIATE LOSS ADVICE')}</u></b>",S["tit"]))
    # Larger gap between title and Regarding section (user requested)
    elems.append(Spacer(1,4*mm))

    # Regarding — bold label LEFT-FLUSH, content wraps under content start.
    # Use a 2-column table: left cell is "Regarding:" (no wrap), right cell is
    # the justified body. This produces clean hanging-indent behavior where
    # wrapped lines line up under the first content word, not under "Regarding:".
    S_reg_lbl = ParagraphStyle("reg_lbl", parent=S["body"],
        leftIndent=0, firstLineIndent=0, alignment=TA_LEFT,
        fontName=BF)
    S_reg_val = ParagraphStyle("reg_val", parent=S["body"],
        leftIndent=0, firstLineIndent=0, alignment=TA_JUSTIFY)
    # A manual header override wins verbatim; otherwise the deterministic
    # 3-line Regarding contract (42).
    _reg_ovr = str(_hdr_override.get("regarding", "") or "").strip()
    reg_text = _reg_ovr if _reg_ovr else _compose_regarding_v2(raw, "")
    if _has_unbreakable_token(reg_text):
        S_reg_val = ParagraphStyle("reg_val_l", parent=S_reg_val,
                                   alignment=TA_LEFT)

    # "Regarding: " at the body font/size, so the label never wraps
    # Wide enough for "Regarding: " in the body font at REPORT_FONT_PT — the
    # label must never wrap. Measured, not guessed, so a font change is safe.
    from reportlab.pdfbase import pdfmetrics as _pdfm
    _LABEL_W = max(21*mm, _pdfm.stringWidth("Regarding:  ", BF, REPORT_FONT_PT))
    reg_table = Table(
        [[Paragraph("<b>Regarding:</b>", S_reg_lbl),
          Paragraph(reg_text, S_reg_val)]],
        colWidths=[_LABEL_W, W - _LABEL_W],
    )
    reg_table.setStyle(TableStyle([
        ("VALIGN", (0,0), (-1,-1), "TOP"),
        ("LEFTPADDING",  (0,0), (-1,-1), 0),
        ("RIGHTPADDING", (0,0), (-1,-1), 0),
        ("TOPPADDING",   (0,0), (-1,-1), 0),
        ("BOTTOMPADDING",(0,0), (-1,-1), 0),
    ]))
    elems.append(reg_table)
    elems.append(Spacer(1,2*mm))

    # ── v2 PAGE 1: gap → survey-brief paragraph → one big photo → page break ──
    elems.append(Spacer(1, 4*mm))
    _p1_brief = _compose_page1_brief(raw, report.get("report_type", "ILA"))
    _S_brief = ParagraphStyle("p1brief", parent=S["body"], alignment=TA_JUSTIFY)
    elems.append(Paragraph(_decorate(_p1_brief, rich=True), _S_brief))
    elems.append(Spacer(1, 4*mm))
    # The page-1 photograph belongs to the FINAL SURVEY REPORT only. Decided
    # from the report type, never from what the documents contain.
    _p1_photos = (_valid_photos(report.get("photo_paths", []))
                  if (report.get("report_type", "ILA") or "").upper() == "FSR"
                  else [])
    if _p1_photos:
        try:
            from reportlab.lib.utils import ImageReader as _IR
            _ir = _IR(_p1_photos[0])
            _iw, _ih = _ir.getSize()
            _scale = min(W / _iw, (118*mm) / _ih)
            _im = Image(_p1_photos[0], width=_iw*_scale, height=_ih*_scale)
            _im.hAlign = "CENTER"
            elems.append(_im)
        except Exception:
            pass
    # Switch to the "Later" template BEFORE ending page 1, so that page 2 onward
    # uses the running text header (logo/ref/name/date) instead of repeating the
    # full-bleed banner images. (Previously this switch happened deep in the
    # section content, which left the banner on pages 2-3.)
    elems.append(NextPageTemplate('Later'))
    elems.append(PageBreak())

    # ── Table renderer ────────────────────────────────────────────────────────
    brd  = colors.HexColor("#94a3b8")
    brds = [("GRID",(0,0),(-1,-1),0.3,brd),("VALIGN",(0,0),(-1,-1),"TOP"),
            ("TOPPADDING",(0,0),(-1,-1),3),("BOTTOMPADDING",(0,0),(-1,-1),3),
            ("LEFTPADDING",(0,0),(-1,-1),4),("RIGHTPADDING",(0,0),(-1,-1),4)]

    def _nested_sum(raw_f, total_w=None):
        """Sum Insured — 3 columns: Sl. No. / Description / Sum Insured or
        Limit of Indemnity.

        The schedule's hierarchy is preserved by indenting Description on the
        row's level, and EVERY row the policy printed is kept even when it
        carries no figure (rendered "Nil"). Rows come from the shared
        _normalize_si_rows(), so this table and the DOCX one cannot drift.
        """
        _tw = (total_w if total_w else COL2) - 2*mm
        w_sl = _tw * 0.11
        w_amt = _tw * 0.34   # wide enough for "5,36,90,00,000.00" on one line
        w_desc = _tw - w_sl - w_amt

        # Phase 14: the Sum Insured table carries its OWN type size. The body
        # font is 12pt (item 21) which turned a 50-row schedule into five
        # pages; this is the one component allowed to be smaller, rather than
        # shrinking the whole report.
        amt_style = ParagraphStyle("si_amt", parent=S["ntv"],
                                   alignment=TA_RIGHT, fontName=NF,
                                   fontSize=SI_FONT_PT, leading=SI_FONT_PT*1.2)
        sl_style = ParagraphStyle("si_sl", parent=S["ntv"], fontName=NF,
                                  fontSize=SI_FONT_PT, leading=SI_FONT_PT*1.2)

        def _desc_style(level, is_section):
            key = f"_si_desc_{level}_{int(is_section)}"
            st = S.get(key)
            if st is None:
                st = ParagraphStyle(key, parent=S["ntv"],
                                    leftIndent=max(0, level - 1) * 8,
                                    fontSize=SI_FONT_PT,
                                    leading=SI_FONT_PT * 1.2,
                                    fontName=BF if is_section else NF)
                S[key] = st
            return st

        rows = _si_budget(_normalize_si_rows(raw_f),
                          (report.get("report_type", "") or "").upper() == "FSR")
        _hdr_style = S.get("_si_hdr")
        if _hdr_style is None:
            _hdr_style = ParagraphStyle("_si_hdr", parent=S["nth"],
                                        fontSize=SI_FONT_PT,
                                        leading=SI_FONT_PT * 1.2)
            S["_si_hdr"] = _hdr_style
        tdata = [[Paragraph(h, _hdr_style) for h in _SI_HEADER]]
        for r in rows:
            is_section = (r["level"] == 0) or r["value_kind"] == "section"
            tdata.append([
                Paragraph(_si_esc(r["sl_no"]), sl_style),
                Paragraph(_si_esc(r["description"]),
                          _desc_style(r["level"], is_section)),
                Paragraph(_si_esc(_si_amount_text(r["amount"])), amt_style),
            ])
        if len(tdata) == 1:
            tdata.append([Paragraph("", sl_style),
                          Paragraph("Sum Insured", _desc_style(1, False)),
                          Paragraph("Awaited", amt_style)])

        # The table may cross a page boundary (deliberate — leaving the rest
        # of the page blank to keep it whole wastes a page). 35.6: the column
        # header belongs to page 1 only, so the continuation carries the
        # remaining data rows with their normal borders and no repeated header.
        t = Table(tdata, colWidths=[w_sl, w_desc, w_amt], splitByRow=1,
                  repeatRows=0)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (-1,0), SEC),
            ("TEXTCOLOR",  (0,0), (-1,0), colors.white),
            ("FONTNAME",   (0,0), (-1,0), BF),
            ("GRID",       (0,0), (-1,-1), 0.4, colors.HexColor("#94a3b8")),
            ("VALIGN",     (0,0), (-1,-1), "TOP"),
            ("TOPPADDING", (0,0), (-1,-1), 2),
            ("BOTTOMPADDING", (0,0), (-1,-1), 2),
            ("LEFTPADDING",   (0,0), (-1,-1), 3),
            ("RIGHTPADDING",  (0,0), (-1,-1), 3),
            ("ALIGN",      (2,1), (2,-1), "RIGHT"),
        ]))
        return t

    def _nested_spec(raw_f, deleted_for_sec=None):
        """
        Item specification table — renders rows that have values AND are not deleted.
        Checks deleted_for_sec for BOTH standard spec keys and custom spec_table_* keys.
        """
        deleted_for_sec = deleted_for_sec or set()
        _tw = COL2 - 3*mm
        nc1 = _tw*0.25; nc2 = _tw - nc1

        # ALL possible spec rows — show whichever have values AND are not deleted
        all_spec_keys = [
            ("Make",       "item_make"),
            ("Model",      "item_model"),
            ("Serial No",  "item_serial"),
            ("YOM",        "item_yom"),
            ("Quantity",       "item_quantity"),
            ("Length / Size",  "item_length"),
            ("Rating",         "item_rating"),
            ("Description",    "item_description"),
        ]

        tdata = []
        for label, key in all_spec_keys:
            # Skip if user deleted this field
            if key in deleted_for_sec:
                continue
            val = _gc(raw_f.get(key, "")).strip()
            if key == "item_description":
                _n, _s = _split_desc_narrative(val)
                val = _clean_spec_text(_split_loss_spec(_s))
                # FSR keeps the Description block here; ILA moves it to Sec. 8
                if _n and (report.get("report_type", "ILA") or "").upper() == "FSR":
                    val = (val + "\nDescription:\n" + _clean_desc_text(_n)).strip("\n")
            if val:  # Any value including "N/A"
                # v19: honor user rename override (_label_<key>) if set
                _ovr = str(raw_f.get(f"_label_{key}", "")).strip()
                eff_label = _ovr if _ovr else label
                # For bullet-style fields (item_description), split inline ➤ markers onto separate lines
                _bul_cell = None
                if key == "item_description" and _multi_items(val):
                    val_norm = re.sub(r'(?<!^)(?<!\n)\s*[➤•]\s*', r'\n• ', val)
                    _bl = [l.strip() for l in val_norm.split("\n") if l.strip()]
                    val_html = "<br/>".join(_bl)
                    if key in _CAPS_KEYS:
                        _bl = [_smart_caps(l, key in _WORDCAPS_KEYS) for l in _bl]
                    # one Paragraph per bullet with reportlab bulletText, so
                    # wrapped lines start under the text, not under the dot.
                    _bul_cell = Table(
                        [[_bullet_para(_decorate(l, rich=(key in _RICH_KEYS)),
                                       S["ntv_bullet"], S["ntv_just"])] for l in _bl],
                        colWidths=[nc2 - 4], splitByRow=1, splitInRow=1)
                    _bul_cell.setStyle(TableStyle([
                        ("VALIGN",(0,0),(-1,-1),"TOP"),
                        ("LEFTPADDING",(0,0),(-1,-1),0),
                        ("RIGHTPADDING",(0,0),(-1,-1),0),
                        ("TOPPADDING",(0,0),(-1,-1),0),
                        ("BOTTOMPADDING",(0,0),(-1,-1),2),
                    ]))
                else:
                    val_html = val.replace("\n", "<br/>")
                # Long description content benefits from justified alignment for clean
                # right edges. Short fields (Make/Model/Serial) stay default left-aligned.
                _is_long_desc = (key == "item_description") or (len(val) > 80)
                _val_style = S["ntv_just"] if (_is_long_desc and "ntv_just" in S) else S["ntv"]
                if key in _CAPS_KEYS:
                    val_html = _smart_caps(val_html, key in _WORDCAPS_KEYS)
                tdata.append([
                    Paragraph(_gl(eff_label), S["ntl"]),
                    _bul_cell if _bul_cell is not None else
                    Paragraph(_decorate(val_html, rich=(key in _RICH_KEYS)), _val_style),
                ])

        # Also include custom "spec_table_" fields added by user (skip deleted ones)
        for key, val in raw_f.items():
            if key.startswith("spec_table_") and val and key not in deleted_for_sec:
                label_key = f"_label_{key}"
                custom_label = raw_f.get(label_key, key.replace("spec_table_", "").replace("_", " ").title())
                tdata.append([
                    Paragraph(_gl(custom_label), S["ntl"]),
                    Paragraph(_gc(val), S["ntv"]),
                ])

        if not tdata:
            tdata = [
                [Paragraph("Description", S["ntl"]),
                 Paragraph("N/A", S["ntv"])],
            ]

        t = Table(tdata, colWidths=[nc1, nc2], repeatRows=0, splitByRow=1, splitInRow=1)
        t.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(0,-1), colors.white),
            ("GRID",(0,0),(-1,-1), 0.4, colors.HexColor("#94a3b8")),
            ("VALIGN",(0,0),(-1,-1),"TOP"),
            ("LEFTPADDING",(0,0),(-1,-1),3),
            ("RIGHTPADDING",(0,0),(-1,-1),6),
            ("TOPPADDING",(0,0),(-1,-1),2),
            ("BOTTOMPADDING",(0,0),(-1,-1),2),
        ]))
        return t

    def _render_section(sec_name, rows):
        if not rows: return
        
        # Check if this section has pp_combined (Policy Purview) which needs special layout
        pp_combined_row = None
        other_rows = []
        for r in rows:
            if r.get("key") == "pp_combined":
                pp_combined_row = r
            else:
                other_rows.append(r)
        
        # Render regular rows in standard 2-column format
        if other_rows:
            tdata = [[Paragraph(sec_name,S["sech"]),""]]
            # FSR v19: bullet-style policy fields rendered in Section 2 — split inline
            # ➤ markers onto multiple lines and use justified alignment for clean edges.
            _BULLET_POLICY_KEYS = {
                "policy_clauses", "policy_warranties", "policy_conditions",
                "policy_exclusions", "policy_addon_covers", "policy_excess",
            }
            _span_rows = []   # (label_row, table_row) pairs drawn full width
            for r in other_rows:
                label = r["label"]; val = r["value"]; key = r["key"]; nt = r.get("nested_table")
                # v19: honor user rename override for any field
                _ovr = str(raw.get(f"_label_{key}", "")).strip() if key else ""
                if _ovr:
                    label = _ovr
                lc = Paragraph(f"{_gl(label)}",S["lbl"])
                if r.get("items_table"):
                    # AFFECTED ITEMS: the FULL content width, one spanned row
                    # (the table repeats its header on every continuation page)
                    _ait_row = len(tdata)
                    tdata.append([_items_table_pdf(
                        r["items_table"], W - 2, S["val"],
                        label=_ovr or r["items_table"]["title"]), ""])
                    _span_rows.append((_ait_row, _ait_row))
                    continue
                if nt and key == "sum_insured_table":
                    # Phase 14: the SI table gets the FULL content width, not
                    # the ~124mm value column. Squeezed into the value cell,
                    # every description wrapped to two or three lines and the
                    # table ran to pages. Label above, table spanning both
                    # columns underneath.
                    _si_label_row = len(tdata)
                    _si_hdr_st = S.get("_si_caption")
                    if _si_hdr_st is None:
                        _si_hdr_st = ParagraphStyle("_si_caption", parent=S["lbl"],
                                                    alignment=TA_CENTER)
                        S["_si_caption"] = _si_hdr_st
                    tdata.append([Paragraph(f"<b>{_gl(label)}</b>", _si_hdr_st), ""])
                    tdata.append([_nested_sum(raw, W - 6), ""])
                    _span_rows.append((_si_label_row, len(tdata) - 1))
                    continue
                elif nt and key == "affected_item_spec":
                    deleted_for_sec = deleted_fields.get(sec_name, set())
                    vc = _nested_spec(raw, deleted_for_sec)
                elif nt and key == "co_insurance_rows":
                    # FSR v19: Co-Insurance table — 3 cols (S.No / Insurer / %)
                    # nt is list-of-lists with first row as header.
                    _coi_data = list(nt or [])
                    if not _coi_data:
                        vc = Paragraph("", S["val"])
                    else:
                        _coi_para = [
                            [Paragraph(f"<b>{str(c)}</b>", S["val"]) for c in _coi_data[0]],
                        ]
                        for _r2 in _coi_data[1:]:
                            _coi_para.append([Paragraph(str(c), S["val"]) for c in _r2])
                        # Distribute col widths: ~12% / 70% / 18%
                        _avail = COL2 - 4  # account for padding
                        _ct = Table(
                            _coi_para,
                            colWidths=[_avail*0.12, _avail*0.70, _avail*0.18],
                            splitByRow=1,
                        )
                        _ct.setStyle(TableStyle([
                            ("VALIGN",(0,0),(-1,-1),"MIDDLE"),
                            ("ALIGN",(0,0),(0,-1),"CENTER"),    # S.No centered
                            ("ALIGN",(2,0),(2,-1),"CENTER"),    # % centered
                            ("ALIGN",(1,0),(1,-1),"LEFT"),      # Insurer left
                            ("FONTSIZE",(0,0),(-1,-1),8.5),
                            ("BACKGROUND",(0,0),(-1,0),colors.HexColor("#e8eef5")),
                            ("GRID",(0,0),(-1,-1),0.3,brd),
                            ("TOPPADDING",(0,0),(-1,-1),3),
                            ("BOTTOMPADDING",(0,0),(-1,-1),3),
                            ("LEFTPADDING",(0,0),(-1,-1),4),
                            ("RIGHTPADDING",(0,0),(-1,-1),4),
                        ]))
                        vc = _ct
                else:
                    # Multi-line value — split on \n, join with <br/>
                    # For bullet policy fields, split inline ➤ markers too
                    _val_str = _gc(val)
                    if key in _BULLET_POLICY_KEYS and _multi_items(_val_str):
                        # Normalize inline ➤ markers (no newlines between them)
                        if "\n" not in _val_str or _val_str.count("\n") < (_val_str.count("➤") + _val_str.count("•")) - 1:
                            _val_str = re.sub(r"(?<!^)(?<!\n)\s*[➤•]\s*", r"\n• ", _val_str)
                    if key in _CAPS_KEYS:
                        _val_str = _smart_caps(_val_str, key in _WORDCAPS_KEYS)
                    lines = [ln for ln in _val_str.split("\n") if ln.strip()]
                    if key in ("insured", "insurer") and len(lines) >= 1:
                        # First line (company name) bold; address lines break at
                        # commas via _wrap_address_lines. Left-aligned — the line
                        # breaks are deliberate, justify would stretch them.
                        _addr = [wl for ln in lines[1:]
                                 for wl in _wrap_address_lines(ln)]
                        parts_v = [f"<b>{lines[0]}</b>"] + _addr
                        vc = Paragraph("<br/>".join(parts_v), S["val"])
                    elif key in _BULLET_POLICY_KEYS:
                        # v21: Each bullet line becomes its own Paragraph with hanging
                        # indent so wrapped lines align under content (not under ➤).
                        # If there are multiple bullet lines, stack them as a sub-table.
                        _bullet_lines = lines if lines else [""]
                        if len(_bullet_lines) > 1:
                            _bstyle = S.get("val_just_bullet",
                                            S.get("val_just", S["val"]))
                            _bul_data = [[_bullet_para(_decorate(ln), _bstyle,
                                                       S.get("val_just", S["val"]))]
                                         for ln in _bullet_lines]
                            _bul_t = Table(_bul_data, colWidths=[COL2 - 4],
                                           splitByRow=1, splitInRow=1)
                            _bul_t.setStyle(TableStyle([
                                ("VALIGN",(0,0),(-1,-1),"TOP"),
                                ("LEFTPADDING",(0,0),(-1,-1),0),
                                ("RIGHTPADDING",(0,0),(-1,-1),6),
                                ("TOPPADDING",(0,0),(-1,-1),0),
                                ("BOTTOMPADDING",(0,0),(-1,-1),2),
                            ]))
                            vc = _bul_t
                        else:
                            vc = _bullet_para(
                                _bullet_lines[0] if _bullet_lines else "",
                                S.get("val_just_bullet",
                                      S.get("val_just", S["val"])),
                                S.get("val_just", S["val"]),
                            )
                    else:
                        # v21: any long-text value (e.g. about_the_insured, insured_claim,
                        # location_of_loss, etc.) gets justified alignment so the right
                        # edge is flush, not ragged. Short values stay default.
                        _long = len(_val_str) > 80
                        _vstyle = (S.get("val_just", S["val"]) if _long else S["val"])
                        _bul = [l for l in lines if _is_marker_line(l.lstrip())]
                        if len(_bul) >= 2:
                            # any multi-bullet value: one Paragraph per bullet so
                            # wrapped lines start under the text, not under the dot
                            _bs = S.get("val_just_bullet", _vstyle)
                            _bt = Table([[_bullet_para(_decorate(l, rich=(key in _RICH_KEYS)),
                                                       _bs, _vstyle)] for l in lines],
                                        colWidths=[COL2 - 4], splitByRow=1, splitInRow=1)
                            _bt.setStyle(TableStyle([
                                ("VALIGN",(0,0),(-1,-1),"TOP"),
                                ("LEFTPADDING",(0,0),(-1,-1),0),
                                ("RIGHTPADDING",(0,0),(-1,-1),6),
                                ("TOPPADDING",(0,0),(-1,-1),0),
                                ("BOTTOMPADDING",(0,0),(-1,-1),2),
                            ]))
                            vc = _bt
                        else:
                            vc = Paragraph(
                                _decorate("<br/>".join(lines) if lines else "",
                                          rich=(key in _RICH_KEYS)), _vstyle)
                tdata.append([lc, vc])
            # No repeatRows — prevents section header from repeating on new page
            t = Table(tdata, colWidths=[COL1, COL2], repeatRows=0, splitByRow=1, splitInRow=1)
            _span_cmds = []
            for _lr, _tr in _span_rows:
                _span_cmds += [("SPAN", (0, _lr), (-1, _lr)),
                               ("SPAN", (0, _tr), (-1, _tr)),
                               ("LEFTPADDING", (0, _tr), (-1, _tr), 1),
                               ("RIGHTPADDING", (0, _tr), (-1, _tr), 1),
                               ("BACKGROUND", (0, _lr), (-1, _tr), colors.white)]
            t.setStyle(TableStyle(brds + _span_cmds + [
                ("BACKGROUND",(0,0),(-1,0),SEC),
                ("TEXTCOLOR",(0,0),(-1,0),colors.white),
                ("SPAN",(0,0),(-1,0)),
                ("ALIGN",(0,0),(-1,0),"CENTER"),
                ("FONTNAME",(0,0),(-1,0),BF),
                ("BACKGROUND",(0,1),(0,-1),colors.white),
                ("TEXTCOLOR",(0,1),(0,-1),colors.black),
                ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f8fafc")]),
            ]))
            elems.append(t)
        elif pp_combined_row:
            # Only pp_combined, so render section header separately
            hdr_t = Table([[Paragraph(sec_name,S["sech"])]], colWidths=[W])
            hdr_t.setStyle(TableStyle([
                ("BACKGROUND",(0,0),(-1,-1),SEC),
                ("TEXTCOLOR",(0,0),(-1,-1),colors.white),
                ("ALIGN",(0,0),(-1,-1),"CENTER"),
                ("FONTNAME",(0,0),(-1,-1),BF),
                ("TOPPADDING",(0,0),(-1,-1),3),("BOTTOMPADDING",(0,0),(-1,-1),3),
            ]))
            elems.append(hdr_t)
        
        # If pp_combined is present, render it as continuous outer-box layout
        if pp_combined_row:
            pp_label = pp_combined_row.get("label", "Policy Purview")
            pp_val = _gc(pp_combined_row.get("value", ""))
            if pp_val:
                # Split on triple newline to get individual points
                pp_points = [p.strip() for p in pp_val.split("\n\n\n") if p.strip()]
                if not pp_points:
                    pp_points = [p.strip() for p in pp_val.split("\n\n") if p.strip()]
                if not pp_points:
                    pp_points = [pp_val.strip()]

                # Build outer-box table: label row + one row per point
                pp_rows_data = []
                pp_rows_data.append([Paragraph(
                    f"<b>{_gl(pp_label)}:</b>",
                    ParagraphStyle("pplbl", parent=S["body"], fontName=BF,
                                   textColor=SEC, spaceBefore=4, spaceAfter=2)
                )])
                for pt in pp_points:
                    _pt_line = pt.replace("\n","<br/>")
                    pp_rows_data.append([_bullet_para(
                        _pt_line, S.get("obsb_bullet", S["obsb"]), S["obsb"])])

                pp_outer = Table(pp_rows_data, colWidths=[W], splitByRow=1)
                pp_outer.setStyle(TableStyle([
                    ("VALIGN",(0,0),(-1,-1),"TOP"),
                    ("TOPPADDING",(0,0),(-1,-1),3),
                    ("BOTTOMPADDING",(0,0),(-1,-1),4),
                    ("LEFTPADDING",(0,0),(-1,-1),8),
                    ("RIGHTPADDING",(0,0),(-1,-1),8),
                    # Continuous outer border
                    ("LINEBEFORE",(0,0),(0,-1),0.5,brd),
                    ("LINEAFTER",(0,0),(0,-1),0.5,brd),
                    ("LINEABOVE",(0,0),(0,0),0.5,brd),
                    ("LINEBELOW",(0,-1),(0,-1),0.5,brd),
                    # Label row styling
                    ("FONTNAME",(0,0),(0,0),BF),
                    ("TEXTCOLOR",(0,0),(0,0),SEC),
                    ("TOPPADDING",(0,0),(0,0),5),
                ]))
                elems.append(pp_outer)

        # Source-documents line under the section (mirrors surveyor practice
        # of "attached as (Annexure - N)" — here by uploaded document name).
        _src_line = _annexure_src_line(rows, report.get("field_provenance", {}))
        if _src_line:
            elems.append(Spacer(1, 0.6*mm))
            elems.append(Paragraph(f"<i>{_src_line}</i>",
                                   S.get("small_grey", S.get("ntv", S["val"]))))

        elems.append(Spacer(1,1*mm))

    # ── Section ordering & names — FSR uses different structure (v19) ──────
    # ILA Order: 1.INSURED, 2.APPOINTMENT, 3.LOSS, 4.PROJECT, 5.SECURITY,
    #            6.SURVEY, 7.PREAMBLE, 8.OBS, 9.POL.LIAB, 10.REMARKS
    # FSR Order (v19): 1.INSURED (slim), 2.POL.PARTICULARS, 3.APPOINTMENT,
    #                  4.LOSS, 5.PROJECT, 6.SECURITY, 7.SURVEY,
    #                  8.PREAMBLE, 9.OBS, 10.ADEQUACY, 11.CLAIM, 12.UW, 13.BREACH
    # v2 CLIENT LAYOUT — ILA and FSR share sections 1-9:
    # 1.PREAMBLE 2.ABOUT 3.INSURED 4.POLICY 5.APPOINTMENT 6.LOSS 7.PROJECT
    # 8.SURVEY 9.OCCURRENCE, then FSR tails 10-13 / ILA tails 10-11.
    _is_fsr_pdf = (report.get("report_type", "") or "").upper() == "FSR"
    SECTION_ORDER = list(_V2_SECTION_ORDER)
    OBS_SEC       = _V2_OBS
    PREAMBLE_SEC  = _V2_PREAMBLE
    LIABILITY_SEC = ""   # ILA tails handled via _v2_tails
    REMARKS_SEC   = ""
    SECTION_89    = []
    SEC_10 = "10. PHOTOGRAPHS"
    all_secs = report.get("sections",{})
    all_secs, _v2_tails = _v2_regroup(all_secs, raw,
                                      report.get("report_type", ""))

    # UI flexibility overrides
    custom_fields   = report.get("custom_fields", {}) or {}
    custom_sections = report.get("custom_sections", []) or []
    hidden_sections = set(report.get("hidden_sections", []) or [])
    photo_paths     = _valid_photos(report.get("photo_paths", []))
    deleted_fields  = {k: set(v or []) for k, v in (report.get("deleted_fields", {}) or {}).items()}
    # Normalized lookups so browser section numbering/plural variants still match.
    _custom_norm  = _norm_map(custom_fields)
    _deleted_norm = {k: set(v or []) for k, v in _norm_map(report.get("deleted_fields", {}) or {}).items()}

    def _rows_with_custom(sn, base_rows):
        """Append custom fields AND inserted fields for a section to its base rows.
        Custom/deleted fields are matched by normalized section name so fields the
        browser attached under a differently-numbered/pluralized section still land
        in the right report section."""
        out = list(base_rows)
        _nkey = _sec_key_norm(sn)
        deleted_for_sec = deleted_fields.get(sn, set()) | _deleted_norm.get(_nkey, set())
        # Legacy custom fields (from "Add Field" button at section bottom)
        _cf_list = custom_fields.get(sn) or _custom_norm.get(_nkey) or []
        for cf in _cf_list:
            key = cf.get("key") or f"custom_{len(out)}"
            if key in deleted_for_sec:
                continue
            val = cf.get("value", "")
            label = cf.get("label", key)
            if not str(val).strip():
                continue
            # avoid duplicating a field the base already carries (rename case)
            _existing = next((r for r in out if r.get("key") == key), None)
            if _existing is not None:
                _existing["label"] = label; _existing["value"] = val
                continue
            out.append({"key": key, "label": label, "value": val, "nested_table": None})
        # Inserted fields (from "Add field here" buttons) — stored in manual_fields
        # with keys like "custom_ins_1_3_0" and labels in "_label_custom_ins_1_3_0"
        sec_num = sn.split(".")[0].strip()
        for k, v in raw.items():
            if k.startswith(f"custom_ins_{sec_num}_") and v and not k.startswith("_label_"):
                if k in deleted_for_sec:
                    continue
                label_k = f"_label_{k}"
                label = raw.get(label_k, k.replace("custom_ins_","").replace("_"," ").title())
                # Avoid duplicates
                if not any(r.get("key") == k for r in out):
                    out.append({"key": k, "label": label, "value": v, "nested_table": None})
        return out

    # Sections 1–6
    # (Template switch to "Later" already happened before the page-1 break.)

    # ── v2 Section 1: PREAMBLE (centered heading, standard para + AI para) ──
    def _v2_prose_box(_title, _paras):
        _rows = [[Paragraph(_title, S["sech"])]]
        _rows += [[_bullet_para(_decorate(_pp, rich=True),
                                S.get("obsb_bullet", S["obsb"]), S["obsb"])]
                  for _pp in _paras if str(_pp).strip()]
        _t = Table(_rows, colWidths=[W], splitByRow=1, repeatRows=0)
        _t.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (0,0), SEC),
            ("TEXTCOLOR",  (0,0), (0,0), colors.white),
            ("ALIGN",      (0,0), (0,0), "CENTER"),
            ("FONTNAME",   (0,0), (0,0), BF),
            ("TOPPADDING", (0,0), (0,0), 3), ("BOTTOMPADDING", (0,0), (0,0), 3),
            ("VALIGN", (0,0), (-1,-1), "TOP"),
            ("TOPPADDING",   (0,1), (0,-1), 5),
            ("BOTTOMPADDING",(0,1), (0,-1), 5),
            ("LEFTPADDING",  (0,1), (0,-1), 8),
            ("RIGHTPADDING", (0,1), (0,-1), 8),
            ("BOX", (0,0), (-1,-1), 0.5, brd),
            ("LINEBELOW", (0,0), (0,0), 0.5, brd),
        ]))
        elems.append(CondPageBreak(18*mm))
        elems.append(_t)
        elems.append(Spacer(1, 2*mm))

    if PREAMBLE_SEC not in hidden_sections:
        _v2_prose_box(PREAMBLE_SEC,
                      _compose_preamble_paras(raw, report.get("report_type", "ILA")))

    # ── v2 Section 2: ABOUT THE INSURED ──
    _about_v = _vary_we(_about_scrub(_gc(raw.get("about_the_insured", ""))))
    if _about_v and _V2_ABOUT not in hidden_sections:
        _about_paras = [pp.strip().replace("\n", "<br/>")
                        for pp in _about_v.split("\n\n") if pp.strip()]
        _v2_prose_box(_V2_ABOUT, _about_paras)

    for sn in SECTION_ORDER:
        if sn in hidden_sections:
            continue
        rows = _rows_with_custom(sn, all_secs.get(sn,[]))
        if rows: _render_section(sn, rows)
        # v2: AI project narrative under the PROJECT DETAILS table
        if sn == "7. PROJECT DETAILS":
            _proj_desc = _gc(raw.get("project_description", ""))
            if _proj_desc:
                _S_pd = ParagraphStyle("projdesc", parent=S["body"],
                                       alignment=TA_JUSTIFY)
                for _pp in _proj_desc.split("\n\n"):
                    _pp = _pp.strip()
                    if _pp:
                        elems.append(Spacer(1, 1.5*mm))
                        elems.append(Paragraph(
                            _decorate(_pp.replace("\n", "<br/>"), rich=True),
                            _S_pd))
                elems.append(Spacer(1, 2*mm))

    # ── Helper: build outer-box table from bullet/paragraph content ─────────
    def _outer_box_table(label_html, content_lines, col_w, brd_col, body_style, label_style):
        """
        Build a continuous outer-box table for a single labeled field.
        
        Layout (all in one Table, splitByRow=1):
          Row 0:  full-width bold field label  (e.g. "Incident In Brief:")
          Row 1+: each bullet point as its own row
        
        Border style:
          - LEFT + RIGHT on ALL rows  → continuous vertical side borders
          - TOP on row 0 only         → top cap
          - BOTTOM on last row only   → bottom cap
          - NO internal horizontal lines → looks like one flowing box
        
        This means ReportLab splits between bullet rows naturally with no gaps.
        """
        rows_data = []
        
        # Row 0: field label header
        rows_data.append([Paragraph(label_html, label_style)])
        
        # Rows 1+: one row per bullet/line
        for line in content_lines:
            rows_data.append([Paragraph(line, body_style)])
        
        if not content_lines:
            rows_data.append([Paragraph("", body_style)])
        
        t = Table(rows_data, colWidths=[col_w], splitByRow=1)
        n = len(rows_data)
        t.setStyle(TableStyle([
            ("VALIGN",(0,0),(-1,-1),"TOP"),
            ("TOPPADDING",(0,0),(-1,-1),3),
            ("BOTTOMPADDING",(0,0),(-1,-1),4),
            ("LEFTPADDING",(0,0),(-1,-1),8),
            ("RIGHTPADDING",(0,0),(-1,-1),8),
            # Continuous outer border: left + right on every row
            ("LINEBEFORE",(0,0),(0,-1),0.5,brd_col),
            ("LINEAFTER",(0,0),(0,-1),0.5,brd_col),
            # Top cap on first row only
            ("LINEABOVE",(0,0),(0,0),0.5,brd_col),
            # Bottom cap on last row only
            ("LINEBELOW",(0,-1),(0,-1),0.5,brd_col),
            # Label row styling
            ("FONTNAME",(0,0),(0,0),"Helvetica-Bold"),
            ("TEXTCOLOR",(0,0),(0,0),SEC),
            ("BOTTOMPADDING",(0,0),(0,0),2),
            ("TOPPADDING",(0,0),(0,0),5),
        ]))
        return t

    def _parse_obs_to_lines(val_str):
        """
        Parse observation/bullet field text into list of HTML strings for _outer_box_table.
        Each bullet → one row with ➤ prefix and proper spacing.
        Non-bullet paragraphs → one row each.
        Also handles AI output where multiple ➤ bullets appear on the SAME line (no newlines).
        """
        if not val_str: return []
        
        # FIRST: split on inline ➤/• markers if they appear multiple times without newlines
        # This handles AI output like: "➤ first bullet ➤ second bullet ➤ third bullet"
        # We split BEFORE the ➤ symbol, keeping it as the bullet prefix
        # The canonical list model decides what each line IS (bullet, ordered
        # item at its own level, or plain) — see backend/rag/report_text. This
        # block used to re-decide: it re-prefixed "• " to EVERY line, so an item
        # that already carried the source's own numbering printed as
        # "• 1. First point", and an inline run was split on the bullet glyph
        # alone so numbered items stayed side by side.
        text = normalize_list_text(val_str)
        raw_lines = [l for l in text.split("\n") if l.strip()]
        is_bullets = any(_is_marker_line(l) or l.lstrip().startswith(("-", "*"))
                         for l in raw_lines[:5])

        out = []
        if is_bullets:
            for line in raw_lines:
                is_sub = (line.startswith(("  -", "   -", "    -"))
                          or _list_marker(line)[0] == "sub")
                _kind, _mk = _list_marker(line)
                if _kind == "ordered":
                    clean = line.strip()[len(_mk):].strip()
                else:
                    clean = re.sub(r"^[\s]*[•◦\-\*►➤]\s*", "", line).strip()
                if not clean: continue
                # An ordered item keeps its OWN marker; only an unmarked or
                # bullet line is given the canonical bullet. Never both.
                pfx = (f"{_mk} " if _kind == "ordered"
                       else "&nbsp;&nbsp;&nbsp;&nbsp;‐ " if is_sub else "• ")
                if "|" in clean and clean.count("|") >= 2:
                    parts = [p.strip() for p in clean.split("|")]
                    st_text = " | ".join(
                        f"<b>{p.split(':')[0].strip()}</b>: {p.split(':',1)[1].strip()}"
                        if ':' in p else p for p in parts)
                    out.append(f"{pfx}{st_text}")
                else:
                    out.append(f"{pfx}{clean}")
        else:
            paras = val_str.split("\n\n")
            for p in paras:
                p = p.strip().replace("\n","<br/>")
                if p: out.append(p)
        return out

    # Section 7 — PREAMBLE (v1 path, dormant: v2 renders the preamble up-front)
    preamble_val = _gc(raw.get("preamble", ""))
    preamble_custom = custom_fields.get(PREAMBLE_SEC, [])
    if False and (preamble_val or preamble_custom):
        if preamble_val:
            # Build ONE table: row 0 = navy header, rows 1..n = paragraph rows.
            # Because it is a single splittable table, ReportLab keeps the header
            # with the first paragraph and splits BETWEEN paragraphs when space
            # runs out — so the long preamble flows across the page break with
            # NO big empty gap after the previous section, and the header is
            # never orphaned. Fully flexible to any preamble length.
            pream_lines = _parse_obs_to_lines(preamble_val)
            if not pream_lines:
                pream_lines = [preamble_val.replace("\n", "<br/>")]

            rows = [[Paragraph(PREAMBLE_SEC, S["sech"])]]
            rows += [[Paragraph(_decorate(line, rich=True),
                                S.get("obsb_bullet", S["obsb"])
                                if re.sub(r"<[^>]+>", "", line).lstrip().startswith(("\u2022", "\u27a4"))
                                else S["obsb"])]
                     for line in pream_lines]
            pream_t = Table(rows, colWidths=[W], splitByRow=1, repeatRows=0)
            pream_t.setStyle(TableStyle([
                # header row styling
                ("BACKGROUND", (0,0), (0,0), SEC),
                ("TEXTCOLOR",  (0,0), (0,0), colors.white),
                ("ALIGN",      (0,0), (0,0), "CENTER"),
                ("FONTNAME",   (0,0), (0,0), BF),
                ("TOPPADDING", (0,0), (0,0), 3), ("BOTTOMPADDING", (0,0), (0,0), 3),
                # body rows
                ("VALIGN", (0,0), (-1,-1), "TOP"),
                ("TOPPADDING",   (0,1), (0,-1), 5),
                ("BOTTOMPADDING",(0,1), (0,-1), 5),
                ("LEFTPADDING",  (0,1), (0,-1), 8),
                ("RIGHTPADDING", (0,1), (0,-1), 8),
                # outer box around the whole thing
                ("BOX", (0,0), (-1,-1), 0.5, brd),
                ("LINEBELOW", (0,0), (0,0), 0.5, brd),
            ]))
            # Small guard so the header never lands in the last sliver of a page.
            elems.append(CondPageBreak(18*mm))
            elems.append(pream_t)
        else:
            hdr_t = Table([[Paragraph(PREAMBLE_SEC, S["sech"])]], colWidths=[W])
            hdr_t.setStyle(TableStyle([
                ("BACKGROUND",(0,0),(-1,-1),SEC),
                ("TEXTCOLOR",(0,0),(-1,-1),colors.white),
                ("ALIGN",(0,0),(-1,-1),"CENTER"),
                ("FONTNAME",(0,0),(-1,-1),BF),
                ("TOPPADDING",(0,0),(-1,-1),3),("BOTTOMPADDING",(0,0),(-1,-1),3),
                ("BOX",(0,0),(-1,-1),0.5,brd),
            ]))
            elems.append(CondPageBreak(14*mm))
            elems.append(hdr_t)

        for cf in preamble_custom:
            cf_label = cf.get("label",""); cf_val = cf.get("value","")
            if cf_val:
                cf_lines = _parse_obs_to_lines(cf_val)
                cf_t = _outer_box_table(f"<b>{_gl(cf_label)}:</b>", cf_lines, W, brd, S["obsb"], S["obsh"])
                elems.append(cf_t)

    # Section 8 — OCCURRENCE OF LOSS & OBSERVATIONS
    obs = report.get("observations",{})
    if OBS_SEC not in hidden_sections:
        brd2 = colors.HexColor("#94a3b8")

        # Navy section header
        hdr_t = Table([[Paragraph(OBS_SEC, S["sech"])]], colWidths=[W])
        hdr_t.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,-1),SEC),
            ("TEXTCOLOR",(0,0),(-1,-1),colors.white),
            ("ALIGN",(0,0),(-1,-1),"CENTER"),
            ("FONTNAME",(0,0),(-1,-1),BF),
            ("TOPPADDING",(0,0),(-1,-1),3),("BOTTOMPADDING",(0,0),(-1,-1),3),
            ("BOX",(0,0),(-1,-1),0.5,brd2),
        ]))

        # Collect all observation fields
        # FSR = the four separate sub-sections; ILA = one unlabelled bullet
        # list built from the same four fields (_obs_blocks, shared with the
        # DOCX renderer and the features JSON).
        obs_fields_raw = [(l, v) for l, v in _obs_blocks(report, raw, _is_fsr_pdf)
                          if str(v).strip()]
        prov_v = raw.get("provision_amount","")
        if prov_v and prov_v.strip().upper() not in {"","N/A","NA","NONE"}:
            obs_fields_raw.append(("Provision Amount", prov_v))
        for cf in custom_fields.get(OBS_SEC, []):
            if cf.get("value"): obs_fields_raw.append((cf.get("label",""), cf["value"]))

        if obs_fields_raw:
            # Avoid orphaning the navy header at the very bottom of a page.
            elems.append(CondPageBreak(40*mm))
            elems.append(hdr_t)
            # Build ONE big outer-box table containing ALL fields
            # Each field: bold label row + bullet rows
            # Separator line drawn ABOVE each field label row (except first) to visually
            # separate Incident In Brief / Cause of Loss / Nature of Loss etc.
            all_rows_data = []
            label_row_indices = []  # track which rows are field labels

            for field_label, field_val in obs_fields_raw:
                # An ILA's merged block carries no sub-label: the section header
                # already reads "OCCURRENCE OF LOSS & OBSERVATIONS", so the
                # bullets start straight underneath it.
                if str(field_label).strip():
                    label_row_indices.append(len(all_rows_data))
                    all_rows_data.append([Paragraph(
                        f"<b>{_gl(field_label)}</b>",
                        ParagraphStyle("oblbl", parent=S["body"], fontName=BF,
                                       textColor=SEC, spaceBefore=4, spaceAfter=2,
                                       leftIndent=0)
                    )])
                # v20: Cause of Loss is a single flowing paragraph — render as
                # ONE row with justified alignment, no bullet splitting.
                if field_label == "Cause of Loss":
                    # Flatten any stray bullets/line breaks the user may have added
                    _cause_flat = re.sub(r"^\s*[➤•*\-]\s*", "", field_val, flags=re.M)
                    _cause_flat = re.sub(r"\n+", " ", _cause_flat)
                    _cause_flat = re.sub(r"\s{2,}", " ", _cause_flat).strip()
                    # Use the obsb style which is already justified (TA_JUSTIFY)
                    all_rows_data.append([Paragraph(_decorate(_cause_flat, rich=True), S["obsb"])])
                    continue
                content_lines = _parse_obs_to_lines(field_val)
                if not content_lines:
                    content_lines = [field_val.replace("\n","<br/>")]
                for line in content_lines:
                    all_rows_data.append([_bullet_para(
                        _decorate(line, rich=True),
                        S.get("obsb_bullet", S["obsb"]), S["obsb"])])

            obs_table = Table(all_rows_data, colWidths=[W], splitByRow=1, splitInRow=1)
            n_obs = len(all_rows_data)

            style_cmds = [
                ("VALIGN",(0,0),(-1,-1),"TOP"),
                ("TOPPADDING",(0,0),(-1,-1),3),
                ("BOTTOMPADDING",(0,0),(-1,-1),4),
                ("LEFTPADDING",(0,0),(-1,-1),8),
                ("RIGHTPADDING",(0,0),(-1,-1),8),
                # Continuous outer border
                ("LINEBEFORE",(0,0),(0,-1),0.5,brd2),
                ("LINEAFTER",(0,0),(0,-1),0.5,brd2),
                ("LINEABOVE",(0,0),(0,0),0.5,brd2),
                ("LINEBELOW",(0,-1),(0,-1),0.5,brd2),
            ]
            # Separator line above each field label row except the first
            sep_color = colors.HexColor("#94a3b8")
            for idx in label_row_indices[1:]:  # skip first label row (already has outer top border)
                style_cmds.append(("LINEABOVE",(0,idx),(0,idx),0.5,sep_color))
                style_cmds.append(("TOPPADDING",(0,idx),(0,idx),6))

            obs_table.setStyle(TableStyle(style_cmds))
            elems.append(obs_table)

    elems.append(Spacer(1,2*mm))

    # Sections 9–10 — ILA only (FSR skips Policy Liability)
    _is_fsr = report.get("report_type", "ILA").upper() == "FSR"
    if not _is_fsr:
        for sn, _tail_rows in _v2_tails:
            if sn in hidden_sections:
                continue
            rows = _rows_with_custom(sn, _tail_rows)
            if rows: _render_section(sn, rows)

    # Custom user-added sections (rendered between 9 and 10)
    for cs in custom_sections:
        cs_name = cs.get("name", "")
        if not cs_name or cs_name in hidden_sections:
            continue
        cs_rows = []
        for r in cs.get("rows", []):
            key = r.get("key") or f"custom_{len(cs_rows)}"
            label = r.get("label", key)
            val = r.get("value", "")
            cs_rows.append({"key": key, "label": label, "value": val, "nested_table": None})
        if cs_rows:
            _render_section(cs_name, cs_rows)

    # ── FSR-SPECIFIC SECTIONS (9-12) — global-box style matching sections 1-8 width ──
    if _is_fsr:
        _fsr_fields = report.get("raw_fields", {}) or {}

        def _fsr_section_box(title, content_paras):
            """Render FSR section: blue header + content as multiple rows in same bordered box.
            
            Each para is its own row so ReportLab can split rows across pages
            instead of pushing the whole block to a new page (huge gap fix).
            Uses CondPageBreak to prevent the header alone landing at page bottom.
            """
            # Build rows: header row + one row per paragraph
            tdata = [[Paragraph(title, S["sech"])]]
            
            non_empty = [p for p in content_paras if p.strip()]
            if not non_empty:
                tdata.append([Paragraph("<i>[To be provided by the surveyor]</i>", S["val"])])
            else:
                for para in non_empty:
                    tdata.append([Paragraph(para, S["val"])])
            
            t = Table(tdata, colWidths=[W], repeatRows=0, splitByRow=1, splitInRow=1)
            
            style_cmds = [
                # Header row: blue background
                ("BACKGROUND",(0,0),(-1,0),SEC),
                ("TEXTCOLOR",(0,0),(-1,0),colors.white),
                ("ALIGN",(0,0),(-1,0),"CENTER"),
                ("FONTNAME",(0,0),(-1,0),BF),
                # Borders: outer box only — no horizontal lines between content rows
                ("BOX",(0,0),(-1,-1),0.3,brd),
                # Header bottom border
                ("LINEBELOW",(0,0),(-1,0),0.3,brd),
                # Padding
                ("VALIGN",(0,0),(-1,-1),"TOP"),
                ("FONTSIZE",(0,0),(-1,-1),8.5),
                ("TOPPADDING",(0,0),(-1,0),3),
                ("BOTTOMPADDING",(0,0),(-1,0),3),
                # Content rows: tight vertical padding, NO gap between sub-sections
                ("TOPPADDING",(0,1),(-1,-1),3),
                ("BOTTOMPADDING",(0,1),(-1,-1),3),
                ("LEFTPADDING",(0,1),(-1,-1),8),
                ("RIGHTPADDING",(0,1),(-1,-1),8),
            ]
            t.setStyle(TableStyle(style_cmds))
            # CondPageBreak: if less than ~20mm left on page, break to new page
            # so the blue title header doesn't get isolated at page bottom
            elems.extend([CondPageBreak(20*mm), t, Spacer(1,3*mm)])

        # Section 9: Adequacy of Sum Insured
        fsr_9_title = "11. ADEQUACY OF SUM INSURED"
        if fsr_9_title not in hidden_sections:
            adeq_text = _fsr_fields.get("fsr_adequacy_of_si", "") or ""
            paras = [l.strip() for l in adeq_text.split("\n") if l.strip()] if adeq_text.strip() else []
            _fsr_section_box(fsr_9_title, paras)

        # Section 10: Insured's Claim & Assessment of Loss
        fsr_10_title = "12. INSURED'S CLAIM & ASSESSMENT OF LOSS"
        if fsr_10_title not in hidden_sections:
            _fsr_claim_subs = [
                ("Quantity", "fsr_claim_quantity"),
                ("Rates", "fsr_claim_rates"),
                ("Depreciation", "fsr_claim_depreciation"),
                ("Salvage", "fsr_claim_salvage"),
                ("Under Insurance", "fsr_claim_under_insurance"),
                ("Excess", "fsr_claim_excess"),
            ]
            paras10 = []
            for sub_label, sub_key in _fsr_claim_subs:
                sub_val = (_fsr_fields.get(sub_key, "") or "").strip()
                if sub_val:
                    # Normalize inline ➤ markers (no newlines between them)
                    if _multi_items(sub_val) and sub_val.count("\n") < (sub_val.count("➤") + sub_val.count("•")) - 1:
                        sub_val = re.sub(r'(?<!^)(?<!\n)\s*[➤•]\s*', r'\n• ', sub_val)
                    # Bold label + content; line breaks become <br/> for HTML rendering
                    paras10.append(f"<b><u>{sub_label}:</u></b><br/>"
                                   f"{_decorate(sub_val.replace(chr(10), '<br/>'), rich=True)}")
                else:
                    paras10.append(f"<b><u>{sub_label}:</u></b><br/><i>[To be provided]</i>")
            _fsr_section_box(fsr_10_title, paras10)

        # Section 11: Underwriter Liability
        fsr_11_title = "13. UNDERWRITER LIABILITY"
        if fsr_11_title not in hidden_sections:
            pol_type = _fsr_fields.get("type_of_policy", "the subject policy") or "the subject policy"
            uw_amount = (_fsr_fields.get("fsr_uw_liability_amount", "") or "").strip()
            uw_section = (_fsr_fields.get("fsr_uw_damage_section", "") or "").strip()
            # Safety: if uw_section contains preamble garbage, use default
            if uw_section and ("pursuant" in uw_section.lower() or "inspection" in uw_section.lower() or len(uw_section) > 80):
                uw_section = "Material Damage Section"
            if not uw_section:
                uw_section = "Material Damage Section"
            # Same safety for uw_amount
            if uw_amount and ("pursuant" in uw_amount.lower() or "inspection" in uw_amount.lower()):
                uw_amount = ""
            uw_line1 = (f"Based on the terms, conditions, and coverage of the {pol_type}, and subject to "
                        f"applicable excess, depreciation, and salvage deductions, the loss is admissible under "
                        f"{uw_section} of the policy.")
            uw_line2 = (f"Accordingly, the net liability of the underwriters is assessed at Rs. <b>{uw_amount or '[Amount]'}/-</b> "
                        f"on RIV. Based on the information/documents as on date.")
            _fsr_section_box(fsr_11_title, [uw_line1, uw_line2])

        # Section 12: Breach of Warranty
        fsr_12_title = "14. BREACH OF WARRANTY"
        if fsr_12_title not in hidden_sections:
            # P8: honour the user-entered field like the DOCX does — the PDF
            # printed the standard text always, so the same section behaved two
            # different ways in the two formats.
            _bow_text = (_fsr_fields.get("fsr_breach_warranty", "") or "").strip()
            if _bow_text:
                bow_lines = [l.strip() for l in _bow_text.split("\n") if l.strip()]
            else:
                bow_lines = [
                    "As per survey carried out by us, no policy condition or warranty appears to have been breached or violated.",
                    "This report is being submitted without prejudice and is subject to the terms and conditions of the policy of insurance.",
                ]
            _fsr_section_box(fsr_12_title, bow_lines)

    # Section: Photographs — printed for FSR as well as ILA (P8). A report with
    # no photo_paths still prints nothing.
    # An empty PHOTOGRAPHS band is a header advertising nothing — and on an
    # ILA it costs page space that Phase 15 needs. Printed only with photos.
    if photo_paths and SEC_10 not in hidden_sections:
        # Same header strip as every other section: one Paragraph in S["sech"],
        # full content width, same padding — it used to be a raw 9pt string in a
        # 2-cell table, which drew a shorter/differently-sized band.
        pt = Table([[Paragraph(_PHOTO_TITLE, S["sech"])]], colWidths=[W])
        pt.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,-1),SEC),
            ("TEXTCOLOR",(0,0),(-1,-1),colors.white),
            ("ALIGN",(0,0),(-1,-1),"CENTER"),
            ("FONTNAME",(0,0),(-1,-1),BF),
            ("TOPPADDING",(0,0),(-1,-1),3),("BOTTOMPADDING",(0,0),(-1,-1),3),
            ("BOX",(0,0),(-1,-1),0.5,brd2),
        ]))
        elems += [pt, Spacer(1,3*mm)]

        if photo_paths:
            _render_photos_pdf(elems, photo_paths, W)
        elems.append(Spacer(1,5*mm))

    # Quality score intentionally NOT shown in final report (removed per design)

    # Stamp + sign block — allow natural flow to reduce end-of-page blank gaps
    S_sign2 = ParagraphStyle("sg2", parent=S["sign"], spaceBefore=0, spaceAfter=0)
    # Stamp block: everything BELOW stamp image, not beside it
    si = _find_image(_STAMP_PATHS)
    # Phase 15: the sign-off is ~35mm of mostly air. On an ILA it is drawn
    # compact, which is usually the difference between the last section's page
    # and a page carrying nothing but the signature.
    _sg = (3, 3, 6, 4)
    _stamp_wh = (30*mm, 24*mm)
    stamp_parts = [
        Paragraph("<b>Issued Without Prejudice</b>", S["sign"]),
        Spacer(1, _sg[0]*mm),
    ]
    if si:
        try:
            stamp_img = Image(si, width=_stamp_wh[0], height=_stamp_wh[1])
            stamp_img.hAlign = "LEFT"
            stamp_parts.append(stamp_img)
        except Exception: pass
    stamp_parts += [
        Spacer(1, _sg[1]*mm),
        Paragraph("Authorized Signatory", S_sign2),
        Spacer(1, _sg[2]*mm),
        Paragraph("<b>For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT LTD</b>", S_sign2),
        Spacer(1, _sg[3]*mm),
    ]
    # Flowed, never KeepTogether: holding a block together reserves the space
    # it needs, which shows up as a half-page gap when the block does not fit.
    elems.extend(stamp_parts)

    doc.build(elems)

    # ── 2-pass: Add "Page X of Y" format ──
    # Page 1: the number sits above the bottom border/footnote band.
    _stamp_page_numbers(pdf_path)
    _write_features_json(report, reports_dir, session_id)
    from backend.rag.render_fact_audit import audit_artifact
    audit_artifact(report, pdf_path)
    return pdf_path


# ── DOCX Renderer — python-docx (replaces Node.js) ────────────────────────────

def _render_photos_docx(doc, photo_paths):
    """Same 2 x 2 grid as the PDF — equal cells, contain-fit, no stretching."""
    from docx.shared import Cm
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.table import WD_ROW_HEIGHT_RULE

    valid = _valid_photos(photo_paths)
    if not valid:
        return

    total_w_cm = 18.6
    cell_w_cm = total_w_cm / PHOTO_GRID_COLS
    cell_h_cm = 7.6
    per_block = PHOTO_GRID_COLS * PHOTO_GRID_ROWS

    for b in range(0, len(valid), per_block):
        block = valid[b:b + per_block]
        n_rows = (len(block) + PHOTO_GRID_COLS - 1) // PHOTO_GRID_COLS
        t = doc.add_table(rows=n_rows, cols=PHOTO_GRID_COLS)
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        for ci in range(PHOTO_GRID_COLS):
            t.columns[ci].width = Cm(cell_w_cm)
        for ri in range(n_rows):
            row = t.rows[ri]
            row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
            row.height = Cm(cell_h_cm)
            for ci in range(PHOTO_GRID_COLS):
                row.cells[ci].width = Cm(cell_w_cm)   # autofit off needs both
                idx = ri * PHOTO_GRID_COLS + ci
                if idx >= len(block):
                    continue
                path = block[idx]
                ratio = _photo_ratio(path)
                img_w = cell_w_cm - 0.4
                img_h = img_w / ratio
                if img_h > cell_h_cm - 0.4:      # contain-fit
                    img_h = cell_h_cm - 0.4
                    img_w = img_h * ratio
                try:
                    cell = row.cells[ci]
                    cell.paragraphs[0].add_run().add_picture(path, width=Cm(img_w))
                except Exception:
                    pass


def _items_table_docx(doc, tbl: Dict[str, Any], width_cm: float, cell_text, cell_borders,
                      cell_bg, label: str = "", keep_groups: bool = False,
                      keep_short_rows: bool = False):
    """The AFFECTED ITEMS table as a TOP-LEVEL Word table across the full content
    width (the DOCX twin of _items_table_pdf). A top-level table, never one nested
    in a cell: only a top-level table repeats its header rows (w:tblHeader) on the
    pages it continues on. No fixed row height; oversized rows may flow. Fire ILA
    alone opts into keeping short data rows whole. Autofit and widths stay fixed.
    """
    from docx.shared import Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from backend.rag.affected_items import align_of
    al = {"left": AL.LEFT, "center": AL.CENTER, "right": AL.RIGHT}
    from docx.shared import Pt
    from docx.enum.text import WD_LINE_SPACING
    cols = tbl["columns"]
    cw = [width_cm * f for f in tbl["widths"]]

    def sep():
        # Word MERGES body tables that touch: the items table would become rows of
        # the table above it and its header rows would never repeat. A hairline
        # paragraph keeps the tables apart without a visible gap.
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = pf.space_after = Pt(0)
        pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        pf.line_spacing = Pt(1)
        p.add_run("").font.size = Pt(1)
    sep()
    t = doc.add_table(rows=0, cols=len(cols))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for c, w in zip(t.columns, cw):
        c.width = Cm(w)                # the grid itself (a fixed layout reads it)

    def add(cells_text, bold=False, aligns=None, bg=None, span=False, header=False):
        row = t.add_row()
        trPr = row._tr.get_or_add_trPr()
        if header:
            h = OxmlElement("w:tblHeader")
            h.set(qn("w:val"), "true")
            trPr.append(h)
        cells = row.cells
        for c, w in zip(cells, cw):
            c.width = Cm(w)
        if span:
            c = cells[0].merge(cells[-1])
            cell_borders(c)
            if bg:
                cell_bg(c, bg)
            cell_text(c, _annex_apply(cells_text[0]), size=REPORT_FONT_PT - 1, bold=bold,
                      align=al[(aligns or ["left"])[0]])
            return
        for i, (c, v) in enumerate(zip(cells, cells_text)):
            cell_borders(c)
            if bg:
                cell_bg(c, bg)
            cell_text(c, _annex_apply(v), size=REPORT_FONT_PT - 1, bold=bold,
                      align=al[(aligns or ["left"] * len(cols))[i]])
            c.vertical_alignment = WD_ALIGN_VERTICAL.TOP

    if label:
        add([label], bold=True, aligns=["center"], span=True, header=True)
    add(tbl["headers"], bold=True, bg="E8EEF5", header=True,
        aligns=["center" if c in ("sno", "quantity") else "left" for c in cols])
    for b in tbl["body"]:
        if "group" in b:
            add([b["group"]], bold=True, bg="F8FAFC", span=True)
            if keep_groups:
                # (Fire ILA) a group heading never ends a page apart from its first
                # item: the row stays whole and keeps with the next one
                gr = t.rows[-1]
                trPr = gr._tr.get_or_add_trPr()
                cs = OxmlElement("w:cantSplit")
                cs.set(qn("w:val"), "true")
                trPr.append(cs)
                for p in gr.cells[0].paragraphs:
                    p.paragraph_format.keep_with_next = True
        else:
            add(b["cells"], aligns=[align_of(c, v) for c, v in zip(cols, b["cells"])])
            if keep_short_rows:
                # A few lines should not leave their item/quantity on one page
                # and their damage wording on the next. Long rows still flow;
                # no keep-with-next chain is added between independent items.
                lines = max((_text_lines(str(v), max(5, w * 10 - 4), REPORT_FONT_PT - 1)
                             for v, w in zip(b["cells"], cw)), default=1)
                if lines <= 12 and not any(len(word) > 80 for v in b["cells"] for word in str(v).split()):
                    cs = OxmlElement("w:cantSplit")
                    cs.set(qn("w:val"), "true")
                    t.rows[-1]._tr.get_or_add_trPr().append(cs)
    sep()                              # and apart from the table that resumes below
    return t


def _fire_docx_story(doc, model, report, _set_font, _cell_bg, _cell_borders,
                     _cell_text, _section_header_row, _bullet_hang,
                     _page_of_pages, NAVY, WHITE, NSTR):
    """The Fire ILA into an open python-docx Document whose page-1 banner and
    first-page footer _render_docx already placed. Mirrors _fire_pdf_story
    element for element, from the same compose_fire_ila model and with the
    DOCX renderer's own helpers, so the Word file is the PDF's twin."""
    from docx.shared import Pt, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH as AL
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
    from docx.enum.section import WD_SECTION
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement

    p1 = model["page1"]
    W_CM, C1_CM = 18.6, 6.2
    from docx.shared import RGBColor
    RED = RGBColor.from_string(FIRE_USER_FILL_HEX.lstrip("#"))

    def runs(p, text, **fmt):
        """`text` as runs; a value left for the surveyor prints RED; a citation
        prints as its number (the PDF's twin)."""
        text = _annex_apply(str(text or ""))
        pos = 0
        for m in FIRE_USER_FILL_RE.finditer(text):
            if m.start() > pos:
                _set_font(p.add_run(text[pos:m.start()]), **fmt)
            _set_font(p.add_run(m.group(0)), **dict(fmt, color=RED))
            pos = m.end()
        if pos < len(text) or not text:
            _set_font(p.add_run(text[pos:]), **fmt)

    def para(container, text="", bold=False, italic=False, underline=False,
             align=AL.LEFT, after=2, size=None, color=None, first=False):
        p = container.paragraphs[0] if first else container.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_after = Pt(after)
        p.paragraph_format.space_before = Pt(0)
        if text:
            r = p.add_run(text)
            _set_font(r, bold=bold, italic=italic, color=color, force_size=size)
            r.underline = underline
        return p

    def widths(table, cms):
        table.autofit = False          # Word ignores widths while autofit is on
        for row in table.rows:
            cells = row.cells
            if len({id(c._tc) for c in cells}) == len(cms):
                for c, w in zip(cells, cms):
                    c.width = Cm(w)

    def no_borders(table):
        for row in table.rows:
            for c in row.cells:
                tcPr = c._tc.get_or_add_tcPr()
                b = OxmlElement("w:tcBorders")
                for side in ("top", "left", "bottom", "right"):
                    e = OxmlElement(f"w:{side}")
                    e.set(qn("w:val"), "none")
                    b.append(e)
                tcPr.append(b)

    def no_split(row):
        """The row never breaks across pages (Word moves it whole)."""
        cs = OxmlElement("w:cantSplit")
        cs.set(qn("w:val"), "true")
        row._tr.get_or_add_trPr().insert(0, cs)

    def exact_row(row, height_cm):
        """A row of EXACTLY this height that never breaks across pages (photo slots)."""
        from docx.enum.table import WD_ROW_HEIGHT_RULE
        row.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
        row.height = Cm(height_cm)
        no_split(row)

    def photo_cell(cell, path, box_w_cm, box_h_cm, keep=False):
        """`path` contain-fitted and centred in `cell` (aspect kept, never stretched)."""
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        p = cell.paragraphs[0]
        p.alignment = AL.CENTER
        pf = p.paragraph_format
        pf.space_before = pf.space_after = Pt(0)
        pf.line_spacing = 1.0
        pf.keep_with_next = keep
        if path:
            w, h = _contain(path, box_w_cm, box_h_cm)
            try:
                p.add_run().add_picture(path, width=Cm(w), height=Cm(h))
            except Exception:
                pass

    def hairline():
        """A 1-pt paragraph: Word MERGES tables that touch."""
        from docx.enum.text import WD_LINE_SPACING
        p = doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = pf.space_after = Pt(0)
        pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
        pf.line_spacing = Pt(1)
        p.add_run("").font.size = Pt(1)
        return p

    p1_photo, photos = fire_photo_plan(report, model)
    n_pre = len(doc.paragraphs)          # the page-1 banner's anchor paragraph
    # ── Page 1: identification only; the rest of the page stays blank ────────
    para(doc, after=6)
    for line, after in ((p1["title"], 0), (p1["subtitle"], 14)):
        para(doc, line, bold=True, align=AL.CENTER, after=after,
             size=REPORT_FONT_PT + 2, color=NAVY)
    rt = doc.add_table(rows=1, cols=2)
    _cell_text(rt.cell(0, 0), f"Ref. No. {p1['ref_no']}", bold=True)
    _cell_text(rt.cell(0, 1), p1["date"], bold=True, align=AL.RIGHT)
    widths(rt, (11.6, 7.0))
    no_borders(rt)
    para(doc, after=6)
    il = p1.get("insurer_lines") or []
    for i, ln in enumerate(il):
        para(doc, ln + ("," if i == 0 and len(il) > 1 else ""), bold=(i == 0), after=0)
    para(doc, after=6)
    para(doc, f"INSURERS’ CLAIM NO. {p1['claim_no']}", bold=True, align=AL.CENTER, after=4)
    bx = doc.add_table(rows=0, cols=2)
    bx.alignment = WD_TABLE_ALIGNMENT.CENTER
    for label, value in p1["box"]:
        row = bx.add_row()
        _cell_borders(row.cells[0]); _cell_borders(row.cells[1])
        _cell_text(row.cells[0], label, bold=True)
        _cell_text(row.cells[1], value)
    widths(bx, (7.0, W_CM - 7.0))
    # The page-1 photograph FRAME, its own one-cell table under the box: the
    # surveyor's chosen photograph, else an EMPTY bordered cell of fixed width and
    # exact height -- a picture inserted there in Word fits the cell, and the frame
    # never grows past page 1. Word lays the page out itself, so the room page 1
    # has left is computed from the same geometry: page-1 body (section margins),
    # minus the identification block in the order written above (line pitch from
    # the font's own metrics, wrapped lines measured with it), minus a safety
    # margin -- the row can never reach page 2. Too little room -> no table at all.
    s0 = doc.sections[0]
    body = (s0.page_height - s0.top_margin - s0.bottom_margin) / 36000.0
    L, L13, pt = _word_line_mm(REPORT_FONT_PT), _word_line_mm(REPORT_FONT_PT + 2), 25.4 / 72
    used = (n_pre * L + (L + 6 * pt) + L13 + (L13 + 14 * pt) + L + (L + 6 * pt)
            + sum(_text_lines(x, W_CM * 10, bold=(i == 0)) for i, x in enumerate(il)) * L
            + (L + 6 * pt) + _text_lines(f"INSURERS’ CLAIM NO. {p1['claim_no']}", W_CM * 10, bold=True) * L
            + 4 * pt + sum(max(_text_lines(a, 66.2, bold=True), _text_lines(b, (W_CM - 7.0) * 10 - 3.8)) * L
                           + 0.2 for a, b in p1["box"]))
    room = min(body - used - 0.7 - FIRE_P1_SAFETY_MM, W_CM * 10 * 0.75)
    if room < FIRE_P1_PHOTO_MIN_MM:
        # page 1 too full for a useful frame: none, and a chosen photograph prints
        # first in the grid instead (the PDF twin decides the same way), never lost
        log.warning("page-1 photograph frame not printed: %.0f mm left on page 1", room)
        if p1_photo:
            photos.insert(0, p1_photo)
    else:
        hairline()
        pt_tbl = doc.add_table(rows=1, cols=1)
        pt_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        widths(pt_tbl, (W_CM,))
        exact_row(pt_tbl.rows[0], room / 10)
        _cell_borders(pt_tbl.rows[0].cells[0])
        pd = FIRE_PHOTO_PAD_MM / 10
        photo_cell(pt_tbl.rows[0].cells[0], p1_photo, W_CM - 2 * pd, room / 10 - 2 * pd)

    # ── Pages 2+: their own section with the Fire running header ─────────────
    sec = doc.add_section(WD_SECTION.NEW_PAGE)
    sec.different_first_page_header_footer = False
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.top_margin, sec.bottom_margin = Cm(FIRE_LATER_TOP_MM / 10), Cm(REPORT_MARGIN_CM)
    sec.left_margin = sec.right_margin = Cm(REPORT_MARGIN_CM)
    sec.header_distance = sec.footer_distance = Cm(0.4)
    hdr = sec.header
    hdr.is_linked_to_previous = False
    hdr.paragraphs[0].text = ""
    ht = hdr.add_table(rows=1, cols=2, width=Cm(W_CM))
    _cell_text(ht.cell(0, 0), p1["ref_no"], bold=True)
    ht.cell(0, 0).vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    logo = os.path.join(PROJECT_ROOT, "Logo AKG.jpeg")
    lp = ht.cell(0, 1).paragraphs[0]
    lp.alignment = AL.RIGHT
    if os.path.exists(logo):
        try:
            lp.add_run().add_picture(logo, height=Cm(1.4))
        except Exception:
            pass
    widths(ht, (12.6, 6.0))
    ftr = sec.footer
    ftr.is_linked_to_previous = False
    fp = ftr.paragraphs[0]
    fp.alignment = AL.CENTER
    _page_of_pages(fp, size=9)

    def value_into(cell, value, bold_first=False):
        # left-aligned, as the PDF twin: a justified narrow cell stretches an
        # address or a single clause into wide word gaps
        lines = [ln.strip() for ln in str(value or "").split("\n") if ln.strip()] or [""]
        for i, ln in enumerate(lines):
            p = para(cell, first=(i == 0), after=0)
            if _is_marker_line(ln):
                ln = _bullet_hang(p, ln, 0.5)
            runs(p, ln, bold=(bold_first and i == 0))

    def allow_row_break(row):
        """A text row may break across pages: no w:cantSplit, no fixed height."""
        trPr = row._tr.trPr
        if trPr is not None:
            for tag in ("w:cantSplit", "w:trHeight"):
                for e in trPr.findall(qn(tag)):
                    trPr.remove(e)

    def box_rows(t):
        """The body rows below the heading drawn as ONE box: left / right rules
        on every row, the top rule on the first, the bottom rule on the last."""
        body = t.rows[1:]
        for i, row in enumerate(body):
            c = row.cells[0]
            _cell_borders(c)
            b = c._tc.tcPr.findall(qn("w:tcBorders"))[-1]
            for side, keep in (("top", i == 0), ("bottom", i == len(body) - 1)):
                if not keep:
                    b.find(qn(f"w:{side}")).set(qn("w:val"), "nil")

    def heading(t, title):
        _section_header_row(t, title)
        for p in t.rows[0].cells[0].paragraphs:
            p.paragraph_format.keep_with_next = True   # never alone at a page foot

    last_tbl = last_gap = None
    for s in model["sections"]:
        if s["kind"] == "table":
            t = doc.add_table(rows=1, cols=2)
            t.alignment = WD_TABLE_ALIGNMENT.CENTER
            heading(t, s["title"])
            if s.get("intro"):
                row = t.add_row()
                c = row.cells[0].merge(row.cells[1])
                _cell_borders(c)
                _cell_text(c, s["intro"])
            for r in s["rows"]:
                if r.get("items_table"):
                    # AFFECTED ITEMS: the two-column table ends here, the items
                    # table takes the FULL width, the two columns resume below it
                    widths(t, (C1_CM, W_CM - C1_CM))
                    lab = r["label"] if r["label"] != "AFFECTED ITEMS" else r["items_table"]["title"]
                    _items_table_docx(doc, r["items_table"], W_CM, _cell_text, _cell_borders,
                                      _cell_bg, label=lab, keep_groups=True, keep_short_rows=True)
                    t = doc.add_table(rows=0, cols=2)
                    t.alignment = WD_TABLE_ALIGNMENT.CENTER
                    continue
                row = t.add_row()
                lc, vc = row.cells[0], row.cells[1]
                _cell_borders(lc); _cell_borders(vc)
                _cell_text(lc, r["label"], bold=True)
                lc.vertical_alignment = vc.vertical_alignment = WD_ALIGN_VERTICAL.TOP
                tbl = r.get("table")
                if not tbl:
                    value_into(vc, r.get("value"), r.get("bold_first"))
                    continue
                nt = vc.add_table(rows=0, cols=2)
                # add_table appends after the cell's empty paragraph and adds the
                # closing one Word needs; the leading empty one is only a gap.
                vc._tc.remove(vc.paragraphs[0]._p)
                data = ([(tbl["header"][0], tbl["header"][1], True, False)]
                        + [(d, a, False, n) for d, a, n in tbl["rows"]]
                        + ([("Total", tbl["total"], True, False)] if tbl.get("total") else []))
                # Word ignores keep-lines / keep-with-next inside a nested cell: a schedule of a
                # few lines (<= 10, under a third of a page) moves whole with its label, so its
                # header never ends a page alone; a longer one flows BETWEEN entries, each entry
                # of a few lines kept whole -- never a large blank (the flexible page flow)
                heights = [max(_text_lines(d, 69), _text_lines(a, 43)) for d, a, _b, _n in data]
                if sum(heights) <= 10:
                    no_split(row)
                for i, (d, a, bold, nested) in enumerate(data):
                    dr = nt.add_row()
                    for c in dr.cells:
                        _cell_borders(c)
                        if i == 0:
                            _cell_bg(c, "E8EEF5")
                    _cell_text(dr.cells[0], d, bold=bold)
                    _cell_text(dr.cells[1], a, bold=bold, align=AL.RIGHT)
                    if heights[i] <= 6:
                        no_split(dr)
                    if nested:
                        dr.cells[0].paragraphs[0].paragraph_format.left_indent = Cm(0.4)
                widths(nt, (7.3, 4.7))
            if len(t.rows):
                widths(t, (C1_CM, W_CM - C1_CM))
            else:                     # the items table closed the section: no empty table
                t._tbl.getparent().remove(t._tbl)
            last_tbl, last_gap = (t if len(t.rows) else None), para(doc, after=2)
            continue

        # One table ROW per paragraph / bullet / subsection title: Word paginates
        # between rows, so a section starts in whatever space the page has left
        # and flows on. One body cell holding the whole section was moved to the
        # next page as a block (the heading's keep-with-next pulled it), leaving
        # most of a page blank. The rows draw as one box (box_rows).
        t = doc.add_table(rows=1, cols=1)
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        heading(t, s["title"])

        def cp(align=AL.LEFT, after=REPORT_PARA_SPACE_PT):
            row = t.add_row()
            allow_row_break(row)
            return para(row.cells[0], first=True, align=align, after=after)

        if s["kind"] == "paras":
            # A line break is a paragraph of its own -- never a manual break
            # inside a justified paragraph (Word stretches the line it ends).
            for x in s["paras"]:
                # a VERBATIM section (the surveyor's own typed text) keeps its blank lines
                for ln in (str(x).split("\n") if s.get("verbatim") else
                           [y for y in str(x).split("\n") if y.strip()] or [""]):
                    ln = ln.strip()
                    if not ln and s.get("verbatim"):
                        cp()
                        continue
                    if _is_marker_line(ln):
                        p = cp(after=3)
                        runs(p, _bullet_hang(p, ln, 0.5))
                    else:
                        runs(cp(), ln)
        elif s["kind"] == "bullets" and s.get("numbered"):
            # numbered points, continuous across the visit headings (fire_ila_contract)
            heads = {int(a): b for a, b in s.get("groups") or []}
            for i, x in enumerate(s["items"]):
                if i in heads:
                    hp = cp(align=AL.LEFT, after=2)
                    hp.paragraph_format.keep_with_next = True
                    _set_font(hp.add_run(heads[i]), bold=True)
                p = cp(after=3)
                runs(p, _bullet_hang(p, "%d. " % (i + 1) + x, 0.5))
        elif s["kind"] == "bullets":
            for x in s["items"]:
                p = cp(after=3)
                runs(p, _bullet_hang(p, "• " + x, 0.5))
        elif s["kind"] == "statement":
            def mark(word):
                p = cp(align=AL.LEFT)
                p.paragraph_format.keep_with_next = word == "Quote"
                r = p.add_run(word)
                _set_font(r, bold=True, italic=True)
                r.underline = True
            for entry in _statement_presentation(s):
                k, ln = entry["kind"], entry["text"]
                if k == "marker":
                    mark(ln)
                elif k == "speaker":
                    p = cp(align=AL.LEFT)
                    p.paragraph_format.keep_with_next = True
                    _set_font(p.add_run(ln), bold=True)
                elif k == "note":
                    _set_font(cp(align=AL.LEFT).add_run(_annex_apply(ln)), bold=True, color=RED)
                elif k == "testimony":
                    _set_font(cp().add_run(ln), italic=True)
                else:
                    runs(cp(), ln)
        else:                                                   # subsections
            for sub in s["subsections"]:
                p = cp(align=AL.LEFT, after=2)
                pf = p.paragraph_format
                pf.left_indent, pf.first_line_indent = Cm(0.9), Cm(-0.9)
                pf.tab_stops.add_tab_stop(Cm(0.9))
                pf.keep_with_next = True       # the title row with its FIRST row only
                _set_font(p.add_run(f"{sub['num']}\t{sub['title']}:"), bold=True)
                for x in sub["paras"]:
                    for ln in [y for y in str(x).split("\n") if y.strip()] or [""]:
                        q = cp()
                        q.paragraph_format.left_indent = Cm(0.9)
                        runs(q, ln.strip())
        box_rows(t)
        widths(t, (W_CM,))
        last_tbl, last_gap = t, para(doc, after=2)
        if s["kind"] == "paras" and not any(str(p).strip() for p in s["paras"]):
            # a BLANK section (heading + one empty, editable line) travels with the next
            # section's heading -- never alone at a page foot (the PDF twin's rule)
            for row in t.rows:
                for p in row.cells[0].paragraphs:
                    p.paragraph_format.keep_with_next = True
            last_gap.paragraph_format.keep_with_next = True

    # The declaration's closing paragraph travels with the complete sign-off.
    # Photographs follow the signed report, in the same order as the PDF.
    if last_tbl is not None:
        for p in last_tbl.rows[-1].cells[0].paragraphs:
            p.paragraph_format.keep_with_next = True
        last_gap.paragraph_format.keep_with_next = True
    para(doc, after=10).paragraph_format.keep_with_next = True
    stamp = _find_image(_STAMP_PATHS)
    sign = [para(doc, "Issued Without Prejudice", bold=True, after=2)]
    if stamp:
        try:
            sp = para(doc, after=2)
            sp.add_run().add_picture(stamp, width=Cm(3))
            sign.append(sp)
        except Exception:
            pass
    sign += [para(doc, "Authorized Signatory", after=2),
             para(doc, "For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT. LTD.", bold=True)]
    for p in sign[:-1]:
        p.paragraph_format.keep_with_next = True      # the sign-off stays whole
    # Photograph appendix: unchanged equal 2 x 2 contain-fitted slots.
    groups = [photos[i:i + 4] for i in range(0, len(photos), 4)]
    if groups:
        t10 = doc.add_table(rows=1, cols=1)
        t10.alignment = WD_TABLE_ALIGNMENT.CENTER
        heading(t10, _PHOTO_TITLE)
        widths(t10, (W_CM,))
        para(doc, after=6).paragraph_format.keep_with_next = True
        sw, sh, pd = W_CM / 2, FIRE_PHOTO_ROW_MM / 10, FIRE_PHOTO_PAD_MM / 10
        for gi, g in enumerate(groups):
            if gi:
                hairline()
            n = (len(g) + 1) // 2
            gt = doc.add_table(rows=n, cols=2)
            gt.alignment = WD_TABLE_ALIGNMENT.CENTER
            widths(gt, (sw, sw))
            for c in gt.columns:
                c.width = Cm(sw)
            for ri, row in enumerate(gt.rows):
                exact_row(row, sh)
                for ci, cell in enumerate(row.cells):
                    _cell_borders(cell)
                    k = ri * 2 + ci
                    photo_cell(cell, g[k] if k < len(g) else "", sw - 2 * pd, sh - 2 * pd,
                               keep=ri < n - 1)
        # Word inserts a terminal paragraph after a final table. Its default
        # 11-point paragraph can spill onto an otherwise empty page after a
        # full grid. Supply the required mark explicitly at one point.
        end = doc.add_paragraph()
        end.paragraph_format.space_before = Pt(0)
        end.paragraph_format.space_after = Pt(0)
        end.paragraph_format.line_spacing = Pt(1)
        mark = OxmlElement("w:rPr")
        size = OxmlElement("w:sz")
        size.set(qn("w:val"), "2")
        mark.append(size)
        end._p.get_or_add_pPr().append(mark)



@_isolated_render
def _render_docx(report: Dict, session_id: str) -> str:
    _ANNEX_NB.set(_AnnexNumberer(_annex_known_files(report)))
    if not report.get('canonical_snapshot'):
        _canonical_party_fields(report)
        _revalidate_location(report)
        _reconcile_report_measurements(report)
    _set_insured_name(report)
    # Fire ILA: same document setup, banners and photo grid; the SAME model the
    # PDF prints (compose_fire_ila), so the two files cannot drift apart.
    _fire = _is_fire_ila(report.get("department"), report.get("report_type"))
    _fire_model = (report.get('fire_ila') if report.get('canonical_snapshot') else compose_fire_ila(report)) if _fire else None
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    import copy

    reports_dir = os.getenv("REPORTS_DIR","./storage/generated_reports")
    if not os.path.isabs(reports_dir): reports_dir = os.path.join(PROJECT_ROOT, reports_dir)
    os.makedirs(reports_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    # AKG_{ILA|FSR}_{FY}_{case5}
    ref   = _case_ref(report)
    _rtype_d = report.get("report_type", "ILA").upper()
    _rm   = re.search(r"(\d{2}-\d{2})[/\\](\d{3,6})", str(ref))
    if _rm:
        _fname = f"AKG_{_rtype_d}_{_rm.group(1)}_{_rm.group(2).zfill(5)}"
    else:
        import hashlib
        _fname = f"AKG_{_rtype_d}_{ts}_{hashlib.sha256(session_id.encode()).hexdigest()[:12]}"
    output_dir = os.path.join(reports_dir, uuid.uuid4().hex)
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, f"{_fname}.docx")
    if _is_fire_fsr(report.get("department"), report.get("report_type")):
        # the Bajaj General Fire FSR: the reference template itself, filled from the SAME model
        from backend.rag import fire_fsr as _BFSR, fire_fsr_render as _BFR
        _m = (report.get(_BFSR.MODEL_KEY) if report.get('canonical_snapshot') and report.get(_BFSR.MODEL_KEY)
              else _BFSR.compose(report))
        return _BFR.render_docx(_m, path)

    raw  = report.get("raw_fields",{})
    obs  = report.get("observations",{})
    # Normalize legacy arrow bullets to dot bullets in every string value so the
    # DOCX mirrors the PDF (whose values all pass through _gc).
    def _deep_dot(x):
        if isinstance(x, str):  return _dotify(x)
        if isinstance(x, list): return [_deep_dot(i) for i in x]
        if isinstance(x, dict): return {k: _deep_dot(v) for k, v in x.items()}
        return x
    raw, obs = _deep_dot(raw), _deep_dot(obs)
    secs = _deep_dot(report.get("sections",{}))
    q    = report.get("quality",{})
    issuer = report.get("issuer",{})

    # ── DOCX styling aligned to PDF spec (mirror output) ─────────────────────
    # PDF uses: SEC/NAVY=#010A3B, LBLU=#dbeafe, font=Times, border=#94a3b8.
    # Matching them here makes the Word file visually identical to the PDF.
    NAVY  = RGBColor(0x01, 0x0A, 0x3B)     # was 1a3c6e — now matches PDF SEC
    WHITE = RGBColor(0xFF,0xFF,0xFF)
    LBLU  = "DBEAFE"
    NSTR  = "010A3B"                        # navy fill hex (matches PDF)
    BORDER_HEX = "94A3B8"                   # table grid (matches PDF #94a3b8)
    FONT_NAME  = REPORT_FONT                # matches the PDF body font

    doc = Document()
    # Word "Line and Paragraph Spacing" = 1.5 for every paragraph: no style in
    # this renderer sets line_spacing, so Normal cascades document-wide.
    _norm = doc.styles["Normal"]
    _norm.font.name = REPORT_FONT
    _norm.font.size = Pt(REPORT_FONT_PT)
    _norm.paragraph_format.line_spacing = REPORT_LINE_SPACING
    _norm.paragraph_format.space_after  = Pt(REPORT_PARA_SPACE_PT)
    # Page margins
    for section in doc.sections:
        # Force A4 page geometry (python-docx defaults to US Letter) so the
        # full-bleed banner/footer widths (21cm) reach both page edges and the
        # footer anchors to the true A4 bottom (29.7cm).
        section.page_width  = Cm(21.0)
        section.page_height = Cm(29.7)
        # Mirror PDF page geometry: 12mm/12mm L/R, 18mm bottom. Page-1 top is
        # tiny so the full-bleed banner (added as the first body element) hugs
        # the top edge with no gap; pages 2+ get a larger top margin (set on the
        # second section further below) to make room for the running text header.
        section.top_margin    = Cm(0.1)   # page 1: raised to the banner height below
        section.bottom_margin = Cm(REPORT_MARGIN_CM)
        section.left_margin   = Cm(REPORT_MARGIN_CM)
        section.right_margin  = Cm(REPORT_MARGIN_CM)

    # ── Page-number field helpers (mirror the PDF "Page X of Y") ──────────────
    def _docx_fullbleed(paragraph, img_path, y_cm, w_cm, h_cm):
        """Add a page-anchored, full-bleed image to `paragraph`, positioned at
        absolute page coordinates (x=0, y=y_cm) so it truly touches the page
        edges with no margin/indent gap. Works in both Word and LibreOffice.
        Returns True on success."""
        try:
            from docx.shared import Emu
            EMU = 360000  # EMUs per cm
            run = paragraph.add_run()
            run.add_picture(img_path, width=Cm(w_cm), height=Cm(h_cm))
            drawing = run._r.find(qn("w:drawing"))
            inline = drawing.find(qn("wp:inline"))
            cx = str(int(round(w_cm * EMU))); cy = str(int(round(h_cm * EMU)))
            x_emu = "0"; y_emu = str(int(round(y_cm * EMU)))
            # grab the graphic + docPr + extent from the inline shape
            graphic = inline.find(qn("a:graphic"))
            docPr   = inline.find(qn("wp:docPr"))
            anchor = OxmlElement("wp:anchor")
            for k, v in [("distT","0"),("distB","0"),("distL","0"),("distR","0"),
                         ("simplePos","0"),("relativeHeight","0"),("behindDoc","1"),
                         ("locked","0"),("layoutInCell","1"),("allowOverlap","1")]:
                anchor.set(k, v)
            sp = OxmlElement("wp:simplePos"); sp.set("x","0"); sp.set("y","0"); anchor.append(sp)
            pH = OxmlElement("wp:positionH"); pH.set("relativeFrom","page")
            oH = OxmlElement("wp:posOffset"); oH.text = x_emu; pH.append(oH); anchor.append(pH)
            pV = OxmlElement("wp:positionV"); pV.set("relativeFrom","page")
            oV = OxmlElement("wp:posOffset"); oV.text = y_emu; pV.append(oV); anchor.append(pV)
            ext = OxmlElement("wp:extent"); ext.set("cx",cx); ext.set("cy",cy); anchor.append(ext)
            eff = OxmlElement("wp:effectExtent")
            for s in ("l","t","r","b"): eff.set(s,"0")
            anchor.append(eff)
            anchor.append(OxmlElement("wp:wrapNone"))
            if docPr is not None: anchor.append(docPr)
            if graphic is not None: anchor.append(graphic)
            inline.getparent().replace(inline, anchor)
            return True
        except Exception:
            return False

    def _set_font(run, size=10, bold=False, italic=False, color=None, name=None,
                  force_size=None):
        # Global size: every run in the report is REPORT_FONT_PT (the per-call
        # `size` argument is kept for signature compatibility only). force_size
        # is the one deliberate exception — the Sum Insured table sets its own
        # type size (Phase 14) so a long schedule does not run to five pages.
        run.font.name = name or FONT_NAME
        run.font.size = Pt(force_size or REPORT_FONT_PT)
        run.font.bold = bold; run.font.italic = italic
        if color: run.font.color.rgb = color
        # Ensure the East-Asian/complex-script font also maps to Times so Word
        # does not silently substitute a different face on some runs.
        try:
            rpr = run._element.get_or_add_rPr()
            rfonts = rpr.find(qn("w:rFonts"))
            if rfonts is None:
                rfonts = OxmlElement("w:rFonts"); rpr.append(rfonts)
            for attr in ("w:ascii", "w:hAnsi", "w:cs"):
                rfonts.set(qn(attr), name or FONT_NAME)
        except Exception:
            pass

    def _fld(instr):
        """Return the run elements for a Word field (e.g. PAGE, NUMPAGES)."""
        r_b = OxmlElement("w:r"); fc_b = OxmlElement("w:fldChar")
        fc_b.set(qn("w:fldCharType"), "begin"); r_b.append(fc_b)
        r_i = OxmlElement("w:r"); it = OxmlElement("w:instrText")
        it.set(qn("xml:space"), "preserve"); it.text = instr; r_i.append(it)
        r_e = OxmlElement("w:r"); fc_e = OxmlElement("w:fldChar")
        fc_e.set(qn("w:fldCharType"), "end"); r_e.append(fc_e)
        return [r_b, r_i, r_e]

    def _page_of_pages(paragraph, size=8, bold=False, color=None):
        """Write 'Page {PAGE} of {NUMPAGES}' into paragraph."""
        def _run(text):
            r = paragraph.add_run(text); _set_font(r, size=size, bold=bold, color=color); return r
        _run("Page ")
        for el in _fld("PAGE"): paragraph._p.append(el)
        _run(" of ")
        for el in _fld("NUMPAGES"): paragraph._p.append(el)

    def _bare_page(paragraph, size=9, bold=True, color=None):
        """Write just the current page number (mirrors the reference header)."""
        for el in _fld("PAGE"): paragraph._p.append(el)
        # apply font to the field run(s)
        for r in paragraph.runs:
            _set_font(r, size=size, bold=bold, color=color)

    # ── First-page (Section 0) footer: full-bleed footer banner + page no. ────
    try:
        _sec0 = doc.sections[0]
        # Section 0 is a single page (a section break follows page-1 content), so
        # its regular footer shows only on page 1. No different-first-page needed.
        # Page-1-only header/footer: if page-1 content overflows onto a second
        # page of this section, the banner must NOT be repeated there.
        _sec0.different_first_page_header_footer = True
        _sec0.footer_distance = Cm(0.0)
        _sec0.header_distance = Cm(0.0)
        _fpath0 = os.path.join(PROJECT_ROOT, "Footer.png")
        if not os.path.exists(_fpath0):
            _fpath0 = os.path.join(PROJECT_ROOT, "Footer.jpeg")
        _fpath0 = _trim_white_border(_fpath0) if os.path.exists(_fpath0) else None
        _foot = _sec0.first_page_footer
        _foot.is_linked_to_previous = False
        # the ordinary footer of section 0 stays empty, so an overflow page
        # carries no banner at all
        _sec0.footer.is_linked_to_previous = False
        # Page number line first (sits above the banner image)
        _pnp = _foot.paragraphs[0]
        _pnp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _pnp.paragraph_format.space_before = Pt(0); _pnp.paragraph_format.space_after = Pt(0)
        if not _fire:        # the Fire layout's first page carries no number
            _page_of_pages(_pnp, size=8, bold=False)
        if _fpath0:
            from PIL import Image as _PILImage
            with _PILImage.open(_fpath0) as _fim:
                _fiw, _fih = _fim.size
            _f_aspect = _fih / _fiw
            _fw_cm = 21.0                  # full page width, no side padding
            _fh_cm = FOOTER_BANNER_H_CM or (_fw_cm * _f_aspect)
            # page-1 body stops above the banner (else text prints over it) and
            # the "Page X of Y" line sits just above the banner, not on it
            _sec0.footer_distance = Cm(_fh_cm + 0.1)
            _sec0.bottom_margin   = Cm(_fh_cm + 1.15)
            _fimg_para = _foot.add_paragraph()
            _fimg_para.paragraph_format.space_before = Pt(0)
            _fimg_para.paragraph_format.space_after = Pt(0)
            # page-anchored so it sits flush at the very bottom edge, full width
            if not _docx_fullbleed(_fimg_para, _fpath0, 29.7 - _fh_cm, 21.0, _fh_cm):
                _fimg_para.paragraph_format.left_indent = Cm(-1.2)
                _fimg_para.add_run().add_picture(_fpath0, width=Cm(_fw_cm), height=Cm(_fh_cm))
    except Exception:
        pass

    # Company name reused by the page-2+ running header.
    _docx_company = "AKG Insurance Surveyor & Loss Assessors Pvt. Ltd."

    def _setup_later_section(_sec):
        """Configure the page-2+ section: larger top margin, running header
        (logo top-left / ref below | company name top-right / date below | page
        number centered) and a 'Page X of Y' footer — mirror of the PDF."""
        _sec.different_first_page_header_footer = False
        _sec.page_width  = Cm(21.0); _sec.page_height = Cm(29.7)
        _sec.top_margin    = Cm(2.6)   # room for the 2-row running header
        _sec.bottom_margin = Cm(REPORT_MARGIN_CM)
        _sec.left_margin   = Cm(REPORT_MARGIN_CM); _sec.right_margin = Cm(REPORT_MARGIN_CM)
        _sec.header_distance = Cm(0.4); _sec.footer_distance = Cm(0.4)
        _ref_h  = _case_ref(report, raw, "AKG/26-27/")
        _date_h = _hdr_override.get("date")   or _gc(report.get("generated_at", ""))
        _logo_h = os.path.join(PROJECT_ROOT, "Logo AKG.jpeg")
        # ── Header: a borderless 3-col x 2-row table ─────────────────────────
        _hdr = _sec.header
        _hdr.is_linked_to_previous = False
        _hdr.paragraphs[0].text = ""
        _htab = _hdr.add_table(rows=2, cols=3, width=Cm(18.6))
        _htab.alignment = WD_TABLE_ALIGNMENT.CENTER
        # Widths sized for the body font: "OUR REF No. ..." ~6.2cm on the left,
        # the company name ~8.8cm on the right (row 0 merges the two right cells
        # so the name never wraps).
        _hw = (7.0, 3.1, 8.5)
        for _i, _w in enumerate(_hw):
            _htab.columns[_i].width = Cm(_w)
            for _r in _htab.rows:
                _r.cells[_i].width = Cm(_w)
        _htab.cell(0, 1).merge(_htab.cell(0, 2))
        _NAVY_H = RGBColor(0x1B, 0x3A, 0x5C)
        # Row 0: logo (left) | (blank) | company name (right, bold)
        _c_logo = _htab.cell(0, 0).paragraphs[0]
        _c_logo.alignment = WD_ALIGN_PARAGRAPH.LEFT
        if os.path.exists(_logo_h):
            try: _c_logo.add_run().add_picture(_logo_h, height=Cm(1.0))
            except Exception: pass
        _c_name = _htab.cell(0, 2).paragraphs[0]   # merged cell (1..2)
        _c_name.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        _rn = _c_name.add_run(_docx_company); _set_font(_rn, size=9, bold=True, color=_NAVY_H)
        # Row 1: OUR REF No. (left) | page number (center) | date (right)
        _c_ref = _htab.cell(1, 0).paragraphs[0]
        _c_ref.alignment = WD_ALIGN_PARAGRAPH.LEFT
        _rr = _c_ref.add_run(f"OUR REF No. {_ref_h}"); _set_font(_rr, size=9, bold=True)
        _c_pg = _htab.cell(1, 1).paragraphs[0]
        _c_pg.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _bare_page(_c_pg, size=9, bold=True)
        _c_dt = _htab.cell(1, 2).paragraphs[0]
        _c_dt.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        _rd = _c_dt.add_run(_date_h); _set_font(_rd, size=9, bold=True)
        # thin rule under BOTH rows — ref/page/date stay above the header line
        for _ci in range(3):
            _tcPr = _htab.cell(1, _ci)._tc.get_or_add_tcPr()
            _bds = OxmlElement("w:tcBorders")
            _bot = OxmlElement("w:bottom")
            _bot.set(qn("w:val"), "single"); _bot.set(qn("w:sz"), "6")
            _bot.set(qn("w:color"), "B0BAC4"); _bds.append(_bot)
            _tcPr.append(_bds)
        # ── Footer: Page X of Y centered ─────────────────────────────────────
        _ftr = _sec.footer
        _ftr.is_linked_to_previous = False
        _fp = _ftr.paragraphs[0]
        _fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _page_of_pages(_fp, size=8, bold=False)

    def _para(text="", size=9, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, color=None, space_after=1):
        p = doc.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_after = Pt(space_after)
        p.paragraph_format.space_before = Pt(0)
        if text:
            r = p.add_run(text)
            _set_font(r, size=size, bold=bold, color=color)
        return p

    def _cell_bg(cell, hex_color):
        tc = cell._tc
        tcPr = tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hex_color)
        tcPr.append(shd)

    def _cell_borders(cell):
        tc = cell._tc
        tcPr = tc.get_or_add_tcPr()
        tcBorders = OxmlElement("w:tcBorders")
        for side in ["top","left","bottom","right"]:
            b = OxmlElement(f"w:{side}")
            b.set(qn("w:val"),"single"); b.set(qn("w:sz"),"4")
            b.set(qn("w:space"),"0"); b.set(qn("w:color"),BORDER_HEX)
            tcBorders.append(b)
        tcPr.append(tcBorders)

    def _cell_text(cell, text, size=9, bold=False, color=None,
                   align=WD_ALIGN_PARAGRAPH.LEFT, force_size=None):
        cell.paragraphs[0].clear()
        for i, line in enumerate((text or "").split("\n")):
            if i == 0: p = cell.paragraphs[0]
            else: p = cell.add_paragraph()
            p.alignment = align
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.space_before = Pt(0)
            if force_size:
                p.paragraph_format.line_spacing = 1.0
            r = p.add_run(line.strip())
            _set_font(r, size=size, bold=bold, color=color, force_size=force_size)

    def _section_header_row(table, title):
        row = table.rows[0]
        # Merge all cells in first row
        if len(row.cells) > 1:
            row.cells[0].merge(row.cells[-1])
        cell = row.cells[0]
        _cell_bg(cell, NSTR)
        _cell_borders(cell)
        _cell_text(cell, title, size=10, bold=True, color=WHITE, align=WD_ALIGN_PARAGRAPH.CENTER)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER

    def _write_rich(par, text, size=10, rich=False):
        """Write a value into a docx paragraph. Mirror of the PDF _decorate:
        NOTHING here is bolded (42) — inline <b> markup is stripped and no
        annexure / figure / date is emphasised. `rich` is kept in the
        signature because many call sites pass it."""
        s = _debold(_formal_openers(
            _norm_dates(_annex_apply(_ANNEX_TAG_RE.sub("", str(text or ""))))))
        r = par.add_run(s)
        _set_font(r, size=size, bold=False)

    def _bullet_hang(p, text, indent_cm=0.5):
        """Hanging list item — marker + tab with a tab stop equal to the left
        indent, so the first content char and every wrap line start at the
        same x (wraps no longer drift right of the first line).

        The marker may be a bullet or the source's own ORDERED marker; an
        ordered item used to get no hanging indent at all in Word, because this
        only ever matched the bullet glyphs. It is the same mechanism either
        way, so PDF and DOCX cannot drift apart. An ordered marker needs a
        wider gutter than a bullet, so the indent grows with its width.
        """
        _kind, _mk = _list_marker(text)
        if _kind == "ordered":
            indent_cm = max(indent_cm, 0.35 + 0.19 * len(_mk))
        pf = p.paragraph_format
        pf.left_indent = Cm(indent_cm)
        pf.first_line_indent = Cm(-indent_cm)
        pf.tab_stops.add_tab_stop(Cm(indent_cm))
        if _kind == "ordered":
            return re.sub(r"^\s*" + re.escape(_mk) + r"\s*", _mk + "\t",
                          text, count=1)
        return re.sub(r"^[➤•◦]\s*", "•\t", text, count=1)

    def _data_row(table, label, value, bg_label=False, key="", rich=False):
        """Add a 2-col data row.

        v22 DOCX format alignment with PDF:
        - bg_label=False by default (no blue background on label cells, matches PDF)
        - long value text (>80 chars) is justified for clean both-edge alignment
        - value cells split on \n and on inline ➤ markers (multi-bullet support)
        """
        row = table.add_row()
        lc = row.cells[0]; vc = row.cells[1]
        if bg_label: _cell_bg(lc, LBLU)
        _cell_borders(lc); _cell_borders(vc)
        _cell_text(lc, f"{_gl(label)}", size=10, bold=True)
        lc.vertical_alignment = WD_ALIGN_VERTICAL.TOP

        # Normalize value: split inline ➤ markers onto separate lines if multiple
        _val = value or ""
        if key in _CAPS_KEYS:
            _val = _smart_caps(_val, key in _WORDCAPS_KEYS)
        if _multi_items(_val):
            _val = re.sub(r"(?<!^)(?<!\n)\s*[➤•]\s*", r"\n• ", _val)
        lines = _val.split("\n")
        if key in ("insured", "insurer") and len(lines) > 1:
            # Address lines break at commas; deliberate breaks stay left-aligned
            lines = lines[:1] + [wl for ln in lines[1:]
                                 for wl in _wrap_address_lines(ln)]
        # Decide alignment per line: justified if long text, default otherwise
        # Use justification when total value length > 80 chars (matches PDF behavior)
        _use_justify = len(_val) > 80 and key not in ("insured", "insurer")

        vc.paragraphs[0].clear()
        for i, ln in enumerate(lines):
            if i == 0: p = vc.paragraphs[0]
            else: p = vc.add_paragraph()
            p.paragraph_format.space_after = Pt(0); p.paragraph_format.space_before = Pt(0)
            # v22: justify for long content, with bullet hanging indent for ➤ lines
            stripped_line = ln.strip()
            if _use_justify:
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            if _is_marker_line(stripped_line):
                # ◦ = child bullet — one indent level deeper than parent •
                stripped_line = _bullet_hang(
                    p, stripped_line,
                    1.0 if stripped_line.startswith("◦") else 0.5)
            _write_rich(p, stripped_line, size=10,
                        rich=(rich or key in _RICH_KEYS))
        vc.vertical_alignment = WD_ALIGN_VERTICAL.TOP

    def _add_main_table(title, rows_data):
        """Add a 2-col section table with header row + source-documents line
        (mirrors the PDF's 'Data as per (Annexure: ...)' line)."""
        table = doc.add_table(rows=1, cols=2)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        # col widths: label=6cm, value=rest
        table.columns[0].width = Cm(6.2)
        table.columns[1].width = Cm(12.4)
        _section_header_row(table, title)
        _done = []                    # (table, first data row) the items table closed

        def _main_widths(tb, first):
            tb.autofit = False
            for _wr in list(tb.rows)[first:]:
                if len(_wr.cells) == 2:
                    _wr.cells[0].width = Cm(6.2)
                    _wr.cells[1].width = Cm(12.4)
        _first = 1
        for r in rows_data:
            label = r["label"]; val = r["value"]; key = r["key"]; nt = r.get("nested_table")
            # v19: honor user rename override for DOCX too
            _ovr = str(raw.get(f"_label_{key}", "")).strip() if key else ""
            if _ovr:
                label = _ovr
            if r.get("items_table"):
                # AFFECTED ITEMS: the two-column table ends, the items table takes
                # the FULL width (a top-level table: its header repeats on every
                # page it continues on), the two columns resume below it
                _done.append((table, _first))
                _items_table_docx(doc, r["items_table"], 18.6, _cell_text, _cell_borders,
                                  _cell_bg, label=_ovr or r["items_table"]["title"])
                table = doc.add_table(rows=0, cols=2)
                table.alignment = WD_TABLE_ALIGNMENT.CENTER
                _first = 0
                continue
            if nt and key == "sum_insured_table":
                # Phase 14 (DOCX parity with the PDF): the SI table gets the
                # FULL content width. Label on its own merged row, table on the
                # merged row under it — inside the 12.4cm value column every
                # description wrapped to two or three lines.
                _lrow = table.add_row()
                _lc_m = _lrow.cells[0].merge(_lrow.cells[1])
                _cell_borders(_lc_m)
                _cell_text(_lc_m, f"{_gl(label)}", size=10, bold=True,
                           align=WD_ALIGN_PARAGRAPH.CENTER)
                _lc_m.vertical_alignment = WD_ALIGN_VERTICAL.TOP
                row = table.add_row()
                vc = row.cells[0].merge(row.cells[1])
                _cell_borders(vc)
                vc.vertical_alignment = WD_ALIGN_VERTICAL.TOP

                # Same 3-column Sum Insured table as the PDF, from the same
                # shared normalizer: Sl. No. / Description / Sum Insured or
                # Limit of Indemnity. Hierarchy shows as left indent; a row the
                # policy printed without a figure renders "Nil" rather than
                # being dropped.
                si_rows = _si_budget(
                    _normalize_si_rows(raw),
                    (report.get("report_type", "") or "").upper() == "FSR")
                nt2 = vc.add_table(rows=1, cols=3)
                nt2.alignment = WD_TABLE_ALIGNMENT.LEFT
                # 35.4: full content width (18.6cm) in the PDF's proportions
                # (11% / 55% / 34%). Word IGNORES column widths while autofit
                # is on and re-sized Sl. No. from its content — that is what
                # opened the wide gap before Description. Autofit off plus a
                # width on EVERY cell is the only combination Word honours.
                nt2.autofit = False
                _SI_W_CM = (2.0, 10.3, 6.3)
                for _ci, _w in enumerate(_SI_W_CM):
                    nt2.columns[_ci].width = Cm(_w)
                hrow = nt2.rows[0]
                # 35.6: the column header prints on page 1 only. Word repeats a
                # row marked w:tblHeader on every continuation page, so that
                # marker is deliberately NOT set here.
                for _ci, _htxt in enumerate(_SI_HEADER):
                    hrow.cells[_ci].width = Cm(_SI_W_CM[_ci])
                    _cell_bg(hrow.cells[_ci], NSTR)
                    _cell_borders(hrow.cells[_ci])
                    _cell_text(hrow.cells[_ci], _htxt, size=9, bold=True, color=WHITE,
                               force_size=SI_FONT_PT)
                if not si_rows:
                    si_rows = [{"sl_no": "", "description": "Sum Insured",
                                "amount": "Awaited", "level": 1,
                                "value_kind": "main_si", "key": "sum_insured_table"}]
                for _r in si_rows:
                    _is_sec = (_r["level"] == 0) or _r["value_kind"] == "section"
                    dr = nt2.add_row()
                    for _ci in range(3):
                        dr.cells[_ci].width = Cm(_SI_W_CM[_ci])
                        _cell_bg(dr.cells[_ci], "FFFFFF")
                        _cell_borders(dr.cells[_ci])
                    _cell_text(dr.cells[0], _r["sl_no"], size=9, bold=False,
                               force_size=SI_FONT_PT)
                    _cell_text(dr.cells[1], _r["description"], size=9, bold=_is_sec,
                               force_size=SI_FONT_PT)
                    _cell_text(dr.cells[2], _si_amount_text(_r["amount"]),
                               size=9, bold=False, force_size=SI_FONT_PT)
                    _ind = max(0, _r["level"] - 1) * 0.25
                    if _ind:
                        for _p in dr.cells[1].paragraphs:
                            _p.paragraph_format.left_indent = Cm(_ind)

            elif nt and key == "co_insurance_rows":
                # The PDF has drawn this table since v19; the DOCX never did,
                # so a co-insured policy printed an empty "Co-Insurance
                # Details" row in Word. Same 3 columns as the PDF.
                row = table.add_row()
                lc = row.cells[0]; vc = row.cells[1]
                _cell_borders(lc); _cell_borders(vc)
                _cell_text(lc, f"{_gl(label)}", size=10, bold=True)
                lc.vertical_alignment = WD_ALIGN_VERTICAL.TOP
                _coi_data = [r for r in (nt or []) if r]
                if len(_coi_data) > 1:
                    ct = vc.add_table(rows=0, cols=3)
                    ct.alignment = WD_TABLE_ALIGNMENT.LEFT
                    ct.columns[0].width = Cm(1.4)
                    ct.columns[1].width = Cm(8.4)
                    ct.columns[2].width = Cm(2.3)
                    for _ri, _r in enumerate(_coi_data):
                        cr = ct.add_row()
                        for _ci in range(3):
                            cell = cr.cells[_ci]
                            _cell_bg(cell, NSTR if _ri == 0 else "FFFFFF")
                            _cell_borders(cell)
                            _cell_text(cell, str(_r[_ci]) if _ci < len(_r) else "",
                                       size=9, bold=(_ri == 0),
                                       color=WHITE if _ri == 0 else None)
            elif nt and key == "affected_item_spec":
                row = table.add_row()
                lc = row.cells[0]; vc = row.cells[1]
                # v22: no blue label bg
                _cell_borders(lc); _cell_borders(vc)
                _cell_text(lc, f"{_gl(label)}", size=10, bold=True)
                lc.vertical_alignment = WD_ALIGN_VERTICAL.TOP

                # Flexible: prefer Make/Model if set, else Quantity/Length/Rating/Description
                # CRITICAL: filter out any spec keys the user deleted
                deleted_for_section = _deleted_docx.get(title, set())
                _std = [(l,k) for l,k in [("Make","item_make"),("Model","item_model"),
                        ("Serial No","item_serial"),("YOM","item_yom")]
                        if k not in deleted_for_section]
                _flex = [(l,k) for l,k in [("Quantity","item_quantity"),("Length / Size","item_length"),
                        ("Rating","item_rating"),("Description","item_description")]
                        if k not in deleted_for_section]
                def _has_val(ks):
                    return any(
                        (raw.get(k,"") or "").strip() and
                        (raw.get(k,"") or "").strip().upper() not in {"N/A","NA","NONE"}
                        for _, k in ks)
                active_keys = _std if _has_val(_std) or not _has_val(_flex) else _flex

                # Collect custom spec_table_* fields (skip deleted ones)
                custom_spec_fields = []
                for skey, sval in raw.items():
                    if skey.startswith("spec_table_") and sval and skey not in deleted_for_section:
                        slbl = raw.get(f"_label_{skey}", skey.replace("spec_table_", "").replace("_", " ").title())
                        custom_spec_fields.append((slbl, skey, sval))

                # Build table with standard fields + custom spec_table_ fields
                all_rows = active_keys + custom_spec_fields
                nt2 = vc.add_table(rows=len(all_rows), cols=2)
                nt2.alignment = WD_TABLE_ALIGNMENT.LEFT
                nt2.columns[0].width = Cm(3); nt2.columns[1].width = Cm(9)
                for i, row_data in enumerate(all_rows):
                    dr = nt2.rows[i]
                    # v22: no blue label bg
                    _cell_borders(dr.cells[0]); _cell_borders(dr.cells[1])
                    if len(row_data) == 2:
                        # Standard field: (label, key)
                        rlbl, rkey = row_data
                        # v19: honor user rename override
                        _ovr_sp = str(raw.get(f"_label_{rkey}", "")).strip()
                        if _ovr_sp:
                            rlbl = _ovr_sp
                        _cell_text(dr.cells[0],_gl(rlbl),size=9,bold=True)
                        _v = _gc(raw.get(rkey,""))
                        _cell_text(dr.cells[1], _v if _v.strip() else "", size=9)
                    else:
                        # Custom field: (label, key, value)
                        rlbl, rkey, rval = row_data
                        _cell_text(dr.cells[0],_gl(rlbl),size=9,bold=True)
                        _cell_text(dr.cells[1], _gc(rval), size=9)
            else:
                _data_row(table, label, val, key=key)
        # v24: kill Word autofit — it resized the label column per section from
        # content, so the label/value divider drifted between sections. Fixed
        # layout + explicit per-cell widths pin the divider at 6.2cm everywhere
        # (matches the PDF's COL1 = 62mm).
        for _tb, _f in _done:
            _main_widths(_tb, _f)
        if len(table.rows):
            _main_widths(table, _first)
        else:                         # the items table closed the section
            table._tbl.getparent().remove(table._tbl)
        # Source-documents line under the section — mirrors the PDF's
        # "Data as per (Annexure: ...)" line, italic, small.
        _src_line = _annexure_src_line(rows_data, report.get("field_provenance", {}))
        if _src_line:
            _sp = doc.add_paragraph()
            _sp.paragraph_format.space_before = Pt(1)
            _sp.paragraph_format.space_after = Pt(2)
            _sr = _sp.add_run(_src_line)
            _set_font(_sr, size=8)
            _sr.italic = True
        doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def _preamble_section_docx(sec_title, paras_override=None):
        """Render a prose box section (PREAMBLE / ABOUT THE INSURED) in DOCX.
        Mirrors the PDF: navy header + bordered single-column box."""
        if paras_override is not None:
            pv = "\n".join(str(x) for x in paras_override if str(x).strip())
        else:
            pv = _gc(raw.get("preamble", ""))
        # Mirror the PDF's _parse_obs_to_lines: split inline bullet markers onto
        # their own lines and, when the block is bulleted, prefix unmarked lines.
        if (pv.count("\u2022") + pv.count("\u27a4")) >= 2:
            pv = re.sub(r"(?<!^)(?<!\n)\s*[\u27a4\u2022]\s*", "\n\u2022 ", pv)
        _pv_lines = [l.strip() for l in pv.split("\n") if l.strip()]
        if any(l.startswith(("\u2022", "\u27a4")) for l in _pv_lines):
            pv = "\n".join(
                l if l.startswith(("\u2022", "\u27a4", "-", "*"))
                else "\u2022 " + l
                for l in _pv_lines)
        pcustom = _custom_fields_docx.get(sec_title, [])
        if not pv and not pcustom:
            return
        table = doc.add_table(rows=1, cols=1)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.columns[0].width = Cm(18.6)
        _section_header_row(table, sec_title)
        if pv:
            for para_text in pv.split("\n"):
                if para_text.strip():
                    p2 = doc.add_paragraph()
                    p2.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                    p2.paragraph_format.space_after = Pt(3)
                    _pline = para_text.strip()
                    if _pline.startswith(("\u27a4", "\u2022")):
                        _pline = _bullet_hang(p2, _pline, 0.4)
                    _write_rich(p2, _pline, size=10, rich=True)
        doc.add_paragraph().paragraph_format.space_after = Pt(2)

    def _obs_section(sec_title=None):
        # Header row table. Section number differs by report type (8 ILA / 9 FSR).
        if sec_title is None:
            sec_title = _OBS_SN
        table = doc.add_table(rows=1, cols=1)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.columns[0].width = Cm(18.6)
        _section_header_row(table, sec_title)
        doc.add_paragraph().paragraph_format.space_after = Pt(2)
        # Same builder as the PDF (_obs_blocks): an FSR gets the four separate
        # sub-sections, an ILA one unlabelled bullet list.
        _is_fsr_obs_d = (report.get("report_type", "ILA") or "").upper() == "FSR"
        _lbl2key = {lbl: key for key, lbl in _OCC_LABELS}
        _obs_specs = [(lbl, _lbl2key.get(lbl, "_merged"), v)
                      for lbl, v in _obs_blocks(report, raw, _is_fsr_obs_d)]
        # Provision Amount rides with the occurrence section in the PDF and in
        # the features JSON (_obs_features). Omitting it here printed it in one
        # format only — a PDF/DOCX parity break, and silent data loss.
        _prov_v = raw.get("provision_amount", "")
        if _prov_v and str(_prov_v).strip().upper() not in {"", "N/A", "NA", "NONE"}:
            _obs_specs.append(("Provision Amount", "provision_amount", _prov_v))
        for sub_label, sub_key, val in _obs_specs:
            if not (val and str(val).strip()):
                continue
            # Cause of Loss + Nature are flowing prose; flatten any stray bullets.
            if sub_key in ("cause_of_loss", "nature_extent_of_damage"):
                val = re.sub(r"^\s*[➤•*\-]\s*", "", str(val), flags=re.M)
                val = re.sub(r"\n+", " ", val)
                val = re.sub(r"\s{2,}", " ", val).strip()
            if str(sub_label).strip():
                p = doc.add_paragraph()
                p.paragraph_format.space_after = Pt(2)
                r = p.add_run(sub_label)
                _set_font(r, size=10, bold=True, color=NAVY)
                r.underline = True
            # Split inline bullet markers onto their own lines (mirrors PDF
            # _parse_obs_to_lines) — fixes bullets running on in one paragraph.
            val = str(val)
            if (val.count("\u27a4") + val.count("\u2022")) >= 2:
                val = re.sub(r"(?<!^)(?<!\n)\s*[\u27a4\u2022]\s*", "\n\u2022 ", val)
            for para_text in val.split("\n"):
                if para_text.strip():
                    p2 = doc.add_paragraph()
                    p2.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                    p2.paragraph_format.space_after = Pt(3)
                    _pline = para_text.strip()
                    if _is_marker_line(_pline):
                        _pline = _bullet_hang(p2, _pline, 0.4)
                    _write_rich(p2, _pline, size=10, rich=True)
        doc.add_paragraph().paragraph_format.space_after = Pt(2)

    # ── BUILD DOCUMENT ────────────────────────────────────────────────────────
    # Page-1 header banner (mirror of the PDF full-bleed banner). Added as the
    # first body element so it appears ONLY on page 1; white border cropped and
    # stretched to the full page width (21cm) with the top margin at ~0 so there
    # is no gap above it.
    hi = _trim_white_border(_find_image(_HEADER_PATHS))
    if hi:
        try:
            from PIL import Image as _PILImgH
            with _PILImgH.open(hi) as _him:
                _hiw, _hih = _him.size
            _bw_cm = 21.0
            _bh_cm = HEADER_BANNER_H_CM or (_bw_cm * (_hih / _hiw))
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            # page-anchored full-bleed banner at the very top (x=0, y=0), full
            # page width, edge to edge — no top/side gap.
            if _docx_fullbleed(p, hi, 0.0, 21.0, _bh_cm):
                # push page-1 body content down to just below the banner
                doc.sections[0].top_margin = Cm(_bh_cm + 0.15)
            else:
                p.paragraph_format.left_indent = Cm(-1.2)
                p.add_run().add_picture(hi, width=Cm(_bw_cm), height=Cm(_bh_cm))
        except Exception: pass

    if _fire:
        _fire_docx_story(doc, _fire_model, report, _set_font, _cell_bg,
                         _cell_borders, _cell_text, _section_header_row,
                         _bullet_hang, _page_of_pages, NAVY, WHITE, NSTR)
        doc.save(path)
        _write_fire_provenance_json(report, _fire_model, path)
        from backend.rag.render_fact_audit import audit_artifact
        audit_artifact(report, path)
        return path

    # Ref / WP / Date
    rt = doc.add_table(rows=1, cols=3)
    rt.alignment = WD_TABLE_ALIGNMENT.CENTER
    for c in rt.rows[0].cells:
        tcPr = c._tc.get_or_add_tcPr()
        nbrds = OxmlElement("w:tcBorders")
        for side in ["top","left","bottom","right"]:
            b = OxmlElement(f"w:{side}")
            b.set(qn("w:val"),"none"); nbrds.append(b)
        tcPr.append(nbrds)
        # Zero left/right cell margins so "Ref:" sits flush with the
        # Insurer Claim No. / addressee paragraphs below it.
        tcMar = OxmlElement("w:tcMar")
        for side in ["left","right"]:
            m = OxmlElement(f"w:{side}")
            m.set(qn("w:w"),"0"); m.set(qn("w:type"),"dxa")
            tcMar.append(m)
        tcPr.append(tcMar)
    rt.columns[0].width = Cm(6.2); rt.columns[1].width = Cm(6.2); rt.columns[2].width = Cm(6.2)
    _hdr_override = report.get("header_overrides") or {}
    raw["_header_overrides"] = _hdr_override
    akg_ref = _case_ref(report, raw, "AKG/26-27/")
    date    = _hdr_override.get("date")   or _gc(report.get("generated_at",""))
    _cell_text(rt.rows[0].cells[0], f"Ref: {akg_ref}", size=10, bold=True)
    _cell_text(rt.rows[0].cells[1], "Without Prejudice", size=10, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
    _cell_text(rt.rows[0].cells[2], f"Date: {date}", size=10, bold=True, align=WD_ALIGN_PARAGRAPH.RIGHT)
    # v2: resolve header numbers up-front; Insurer Claim No. sits under Ref.
    pol_no = _gc(raw.get("policy_no",""))
    ins_claim = _gc(raw.get("insured_claim_no","Awaited"))
    # the PDF's twin: the claim number for THIS policy, by relationship
    ins_cn, _cres = report_claim_no(raw, report.get("field_provenance") or {}, _hdr_override)
    if _hdr_override.get("policy_no"): pol_no = _hdr_override["policy_no"]
    if _hdr_override.get("insured_claim_no"): ins_claim = _hdr_override["insured_claim_no"]
    if pol_no: raw["policy_no"] = pol_no
    raw["insurer_claim_no"] = ins_cn or (USER_FILL_PLACEHOLDER if _cres.get("status") == "conflict"
                                         else "Awaited")
    ins_cn = raw["insurer_claim_no"]
    if ins_claim: raw["insured_claim_no"] = ins_claim
    _picn = doc.add_paragraph()
    _picn.paragraph_format.space_after = Pt(2)
    _ricn = _picn.add_run("Insurer Claim No.: ")
    _set_font(_ricn, size=10, bold=True)
    _ricn2 = _picn.add_run(ins_cn if ins_cn else "Awaited")
    _set_font(_ricn2, size=10)

    # Insurer address
    ins_v = _addr_only(_strip_ms(_party_caps(_gc(raw.get("insurer", "")))))
    if ins_v:
        _addr_lines = [ln.strip() for ln in ins_v.split("\n") if ln.strip()]
        _addr_lines = _addr_lines[:1] + [wl for ln in _addr_lines[1:]
                                         for wl in _wrap_address_lines(ln)]
        for _i, ln in enumerate(_addr_lines):
            # First line = company name, bold (mirrors the PDF addressee block)
            _para(ln, size=10, bold=(_i == 0), space_after=0)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)

    # Title
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(3)
    _rtype = report.get("report_type", "ILA")
    r = p.add_run("FINAL SURVEY REPORT" if _rtype == "FSR" else "IMMEDIATE LOSS ADVICE")
    _set_font(r, size=13, bold=True); r.underline = True

    # Regarding (same builder as PDF) with hanging indent
    # A manual header override wins verbatim; otherwise the deterministic
    # 3-line Regarding contract (42).
    _reg_ovr = str(_hdr_override.get("regarding", "") or "").strip()
    reg_text = _reg_ovr if _reg_ovr else _compose_regarding_v2(raw, "")
    # v23: justify + hanging indent with a tab stop equal to the indent, so
    # the first content word and every wrap line start at the same x (mirrors
    # the PDF's 2-col Regarding table; 1.8cm ~= label width "Regarding: ").
    p_reg = doc.add_paragraph()
    # a long policy number cannot wrap; justifying around it opens word-wide
    # gaps on the preceding line, so that one paragraph falls back to left
    p_reg.alignment = (WD_ALIGN_PARAGRAPH.LEFT
                       if _has_unbreakable_token(reg_text)
                       else WD_ALIGN_PARAGRAPH.JUSTIFY)
    p_reg.paragraph_format.space_after = Pt(1)
    # Indent = width of "Regarding: " in the body font, so the label never wraps
    # and a font change does not break the hanging indent.
    _reg_cm = _regarding_indent_cm()
    p_reg.paragraph_format.left_indent = Cm(_reg_cm)
    p_reg.paragraph_format.first_line_indent = Cm(-_reg_cm)
    p_reg.paragraph_format.tab_stops.add_tab_stop(Cm(_reg_cm))
    r0 = p_reg.add_run("Regarding:\t")
    _set_font(r0, size=10, bold=True)
    # regarding may carry <b>...</b> spans (bold policy type + number)
    for _seg in re.split(r"(<b>.*?</b>)", reg_text):
        if not _seg:
            continue
        if _seg.startswith("<b>"):
            _rr = p_reg.add_run(_seg[3:-4]); _set_font(_rr, size=10, bold=True)
        else:
            _rr = p_reg.add_run(_seg); _set_font(_rr, size=10)

    # ── v2 PAGE 1: gap → survey-brief paragraph → one big photo → page break ──
    doc.add_paragraph().paragraph_format.space_after = Pt(4)
    _p1b = doc.add_paragraph()
    _p1b.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    _p1b.paragraph_format.space_after = Pt(6)
    _write_rich(_p1b, _compose_page1_brief(raw, report.get("report_type", "ILA")),
                size=10, rich=True)
    # FSR-only page-1 photograph (mirror of the PDF).
    _p1_photos = (_valid_photos(report.get("photo_paths", []))
                  if (report.get("report_type", "ILA") or "").upper() == "FSR"
                  else [])
    if _p1_photos:
        try:
            from PIL import Image as _PILImg2
            with _PILImg2.open(_p1_photos[0]) as _pim:
                _pw, _ph = _pim.size
            _tw_cm = 18.6
            _th_cm = _tw_cm * _ph / _pw
            if _th_cm > 11.5:
                _th_cm = 11.5
                _tw_cm = _th_cm * _pw / _ph
            _pp = doc.add_paragraph()
            _pp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _pp.add_run().add_picture(_p1_photos[0], width=Cm(_tw_cm), height=Cm(_th_cm))
        except Exception:
            pass
    # End page 1 with a NEW-PAGE section break (not a plain page break) so that
    # pages 2+ live in their own section with the running text header (logo/ref/
    # name/date/page-no) and page-number footer — mirror of the PDF's First/Later
    # page templates. The banner/footer images stay confined to section 0 (page 1).
    try:
        from docx.enum.section import WD_SECTION
        _later_sec = doc.add_section(WD_SECTION.NEW_PAGE)
        _setup_later_section(_later_sec)
    except Exception:
        doc.add_page_break()

    # UI flexibility overrides for DOCX
    _custom_fields_docx   = report.get("custom_fields", {}) or {}
    _custom_sections_docx = report.get("custom_sections", []) or []
    _hidden_docx = set(report.get("hidden_sections", []) or [])
    _photos_docx = _valid_photos(report.get("photo_paths", []))
    _deleted_docx = {k: set(v or []) for k, v in (report.get("deleted_fields", {}) or {}).items()}
    _custom_norm_docx  = _norm_map(_custom_fields_docx)
    _deleted_norm_docx = {k: set(v or []) for k, v in _norm_map(report.get("deleted_fields", {}) or {}).items()}
    _is_fsr_docx = report.get("report_type", "ILA").upper() == "FSR"
    # v2 CLIENT LAYOUT — ILA and FSR share sections 1-9 (mirror of the PDF).
    _OBS_SN = _V2_OBS
    _SECTION_ORDER_DOCX = list(_V2_SECTION_ORDER)
    secs, _v2_tails_docx = _v2_regroup(secs, raw, report.get("report_type", ""))
    _SEC10 = "10. PHOTOGRAPHS"

    def _rows_plus_custom_docx(sn, base):
        out = list(base)
        _nkey = _sec_key_norm(sn)
        deleted_for_sec = _deleted_docx.get(sn, set()) | _deleted_norm_docx.get(_nkey, set())
        _cf_list = _custom_fields_docx.get(sn) or _custom_norm_docx.get(_nkey) or []
        for cf in _cf_list:
            key = cf.get("key") or f"custom_{len(out)}"
            if key in deleted_for_sec:
                continue
            if not str(cf.get("value", "")).strip():
                continue
            _existing = next((r for r in out if r.get("key") == key), None)
            if _existing is not None:
                _existing["label"] = cf.get("label", _existing.get("label", ""))
                _existing["value"] = cf.get("value", "")
                continue
            out.append({
                "key": key,
                "label": cf.get("label", ""),
                "value": cf.get("value", ""),
                "nested_table": None,
            })
        return out

    # ── v2 Section 1: PREAMBLE (standard para + AI para, centered heading) ──
    if _V2_PREAMBLE not in _hidden_docx:
        _preamble_section_docx(
            _V2_PREAMBLE,
            paras_override=_compose_preamble_paras(
                raw, report.get("report_type", "ILA")))
    # ── v2 Section 2: ABOUT THE INSURED ──
    _about_docx = _vary_we(_about_scrub(_gc(raw.get("about_the_insured", ""))))
    if _about_docx and _V2_ABOUT not in _hidden_docx:
        _preamble_section_docx(
            _V2_ABOUT,
            paras_override=[pp.strip() for pp in _about_docx.split("\n\n")
                            if pp.strip()])

    # Sections 3–8 (shared v2 layout)
    for sn in _SECTION_ORDER_DOCX:
        if sn in _hidden_docx:
            continue
        rows = _rows_plus_custom_docx(sn, secs.get(sn,[]))
        if rows: _add_main_table(sn, rows)
        # v2: AI project narrative under the PROJECT DETAILS table
        if sn == "7. PROJECT DETAILS":
            _pd_docx = _gc(raw.get("project_description", ""))
            for _pp in _pd_docx.split("\n\n"):
                _pp = _pp.strip()
                if _pp:
                    _ppar = doc.add_paragraph()
                    _ppar.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                    _ppar.paragraph_format.space_after = Pt(4)
                    _write_rich(_ppar, _pp.replace("\n", " "), size=10, rich=True)

    # OBS section (Section 8 ILA, Section 9 FSR)
    if _OBS_SN not in _hidden_docx:
        _obs_section()

    # Liability section (ILA-only — for FSR, render Sections 10-13 instead)
    if not _is_fsr_docx:
        for sn, _tail_rows_d in _v2_tails_docx:
            if sn in _hidden_docx:
                continue
            rows = _rows_plus_custom_docx(sn, _tail_rows_d)
            if rows: _add_main_table(sn, rows)
    else:
        # FSR-specific Sections 9-12 (mirror PDF structure)
        _fsr_fields_d = report.get("raw_fields", {}) or {}

        def _fsr_section_box_docx(title, content_paras):
            """Render FSR section in DOCX: blue header + content rows in single bordered table.
            Each para is its own row so it splits naturally across pages.
            """
            # Build table: 1 header row + N content rows
            non_empty = [p for p in content_paras if p and p.strip()]
            if not non_empty:
                non_empty = ["[To be provided by the surveyor]"]
            table = doc.add_table(rows=1, cols=1)
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            table.columns[0].width = Cm(18.6)
            _section_header_row(table, title)
            for para in non_empty:
                row = table.add_row()
                cell = row.cells[0]
                _cell_borders(cell)
                cell.paragraphs[0].clear()
                # Multi-line content: each \n becomes a new paragraph in the cell
                # Also split on inline ➤ markers if multiple bullets on one line
                _text = para
                if _multi_items(_text):
                    _text = re.sub(r'(?<!^)(?<!\n)\s*[➤•]\s*', r'\n• ', _text)
                lines = _text.split("\n")
                for i, ln in enumerate(lines):
                    if not ln.strip():
                        continue
                    p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
                    p.paragraph_format.space_after = Pt(0)
                    p.paragraph_format.space_before = Pt(0)
                    # v22: justify long content (>80 chars) to match PDF
                    if len(ln.strip()) > 80:
                        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                    # Hanging indent for bullet lines so wraps align under content
                    _bln = ln.strip()
                    if _is_marker_line(_bln):
                        ln = _bullet_hang(p, _bln)
                    # Bold + underline labels (like "Quantity:")
                    if ":" in ln and not ln.startswith("➤") and not ln.startswith("•"):
                        # Format: "<b><u>Label:</u></b> content"
                        label_part, _, content_part = ln.partition(":")
                        r1 = p.add_run(label_part + ":")
                        _set_font(r1, size=8, bold=True)
                        r1.underline = True
                        if content_part.strip():
                            _write_rich(p, " " + content_part.strip(), size=8, rich=True)
                    else:
                        _write_rich(p, ln.strip(), size=8, rich=True)
                cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
            doc.add_paragraph().paragraph_format.space_after = Pt(2)

        # Section 9: Adequacy of Sum Insured
        fsr_9_title_d = "11. ADEQUACY OF SUM INSURED"
        if fsr_9_title_d not in _hidden_docx:
            adeq_text = (_fsr_fields_d.get("fsr_adequacy_of_si", "") or "").strip()
            paras_9 = [l.strip() for l in adeq_text.split("\n") if l.strip()] if adeq_text else []
            _fsr_section_box_docx(fsr_9_title_d, paras_9)

        # Section 10: Insured's Claim & Assessment of Loss
        fsr_10_title_d = "12. INSURED'S CLAIM & ASSESSMENT OF LOSS"
        if fsr_10_title_d not in _hidden_docx:
            _fsr_claim_subs_d = [
                ("Quantity", "fsr_claim_quantity"),
                ("Rates", "fsr_claim_rates"),
                ("Depreciation", "fsr_claim_depreciation"),
                ("Salvage", "fsr_claim_salvage"),
                ("Under Insurance", "fsr_claim_under_insurance"),
                ("Excess", "fsr_claim_excess"),
            ]
            paras_10 = []
            for sub_label, sub_key in _fsr_claim_subs_d:
                sub_val = (_fsr_fields_d.get(sub_key, "") or "").strip()
                if sub_val:
                    paras_10.append(f"{sub_label}:\n{sub_val}")
                else:
                    paras_10.append(f"{sub_label}:\n[To be provided]")
            _fsr_section_box_docx(fsr_10_title_d, paras_10)

        # Section 11: Underwriter Liability
        fsr_11_title_d = "13. UNDERWRITER LIABILITY"
        if fsr_11_title_d not in _hidden_docx:
            pol_type_d = _fsr_fields_d.get("type_of_policy", "the subject policy") or "the subject policy"
            uw_amount_d = (_fsr_fields_d.get("fsr_uw_liability_amount", "") or "").strip()
            uw_section_d = (_fsr_fields_d.get("fsr_uw_damage_section", "") or "").strip()
            if uw_section_d and ("pursuant" in uw_section_d.lower() or "inspection" in uw_section_d.lower() or len(uw_section_d) > 80):
                uw_section_d = "Material Damage Section"
            if not uw_section_d:
                uw_section_d = "Material Damage Section"
            if uw_amount_d and ("pursuant" in uw_amount_d.lower() or "inspection" in uw_amount_d.lower()):
                uw_amount_d = ""
            uw_line1 = (f"Based on the terms, conditions, and coverage of the {pol_type_d}, and subject to "
                        f"applicable excess, depreciation, and salvage deductions, the loss is admissible under "
                        f"{uw_section_d} of the policy.")
            uw_line2 = (f"Accordingly, the net liability of the underwriters is assessed at Rs. {uw_amount_d or '[Amount]'}/- "
                        f"on RIV. Based on the information/documents as on date.")
            _fsr_section_box_docx(fsr_11_title_d, [uw_line1, uw_line2])

        # Section 12: Breach of Warranty
        fsr_12_title_d = "14. BREACH OF WARRANTY"
        if fsr_12_title_d not in _hidden_docx:
            bow_text_d = (_fsr_fields_d.get("fsr_breach_warranty", "") or "").strip()
            if bow_text_d:
                bow_lines = [l.strip() for l in bow_text_d.split("\n") if l.strip()]
            else:
                bow_lines = [
                    "As per survey carried out by us, no policy condition or warranty appears to have been breached or violated.",
                    "This report is being submitted without prejudice and is subject to the terms and conditions of the policy of insurance.",
                ]
            _fsr_section_box_docx(fsr_12_title_d, bow_lines)

    # Custom user-added sections
    for cs in _custom_sections_docx:
        cs_name = cs.get("name", "")
        if not cs_name or cs_name in _hidden_docx:
            continue
        cs_rows = [{
            "key": r.get("key") or f"custom_{i}",
            "label": r.get("label", ""),
            "value": r.get("value", ""),
            "nested_table": None,
        } for i, r in enumerate(cs.get("rows", []))]
        if cs_rows:
            _add_main_table(cs_name, cs_rows)

    # Section 10 — Photographs. Printed for FSR as well as ILA (P8).
    _is_fsr_docx = report.get("report_type", "ILA").upper() == "FSR"
    # No photos, no band — same rule as the PDF.
    if _photos_docx and _SEC10 not in _hidden_docx:
        t10 = doc.add_table(rows=1, cols=1)
        t10.alignment = WD_TABLE_ALIGNMENT.CENTER
        # autofit ON let Word stretch this one-cell table to the full page,
        # so the photographs strip was wider than every other section header.
        t10.autofit = False
        t10.columns[0].width = Cm(18.6)
        _section_header_row(t10, _PHOTO_TITLE)
        # 35.12: the heading only. The empty bordered row that used to follow
        # printed as a blue box between the heading and the photographs; the
        # images are added as their own grid below and need no container.
        for _r10 in t10.rows:
            _r10.cells[0].width = Cm(18.6)
        doc.add_paragraph().paragraph_format.space_after = Pt(6)

        # Add photos (size-aware layout for DOCX)
        if _photos_docx:
            _render_photos_docx(doc, _photos_docx)

    doc.add_paragraph().paragraph_format.space_after = Pt(10)

    doc.add_paragraph().paragraph_format.space_after = Pt(6)

    # Stamp + sign
    si = _find_image(_STAMP_PATHS)
    if si:
        try:
            _para("Issued Without Prejudice", size=10, bold=True)
            p_img = doc.add_paragraph()
            p_img.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p_img.paragraph_format.space_after = Pt(2)
            p_img.add_run().add_picture(si, width=Cm(3))
            _para("Authorized Signatory", size=10, space_after=2)
            _para("For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT LTD", size=10, bold=True)
        except Exception:
            _para("Issued Without Prejudice", size=10, bold=True)
            _para("Authorized Signatory", size=10)
            _para("For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT LTD", size=10, bold=True)
    else:
        _para("Issued Without Prejudice", size=10, bold=True)
        _para("Authorized Signatory", size=10)
        _para("For: AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT LTD", size=10, bold=True)

    doc.save(path)
    _write_features_json(report, reports_dir, session_id)
    from backend.rag.render_fact_audit import audit_artifact
    audit_artifact(report, path)
    return path


# ── API Routes ────────────────────────────────────────────────────────────────
@router.post("/report/generate")
async def generate_report(req: ReportRequest): return _generate_report_impl(req)

@router.post("/report/pdf")
async def generate_pdf(req: ReportRequest):
    gen = _generate_report_impl(req)
    try:
        pdf = _render_pdf(gen["report"], req.session_id)
        return FileResponse(pdf, media_type="application/pdf", filename=os.path.basename(pdf))
    except Exception as e: raise HTTPException(500, f"PDF failed: {e}")

@router.post("/report/docx")
async def generate_docx_api(req: ReportRequest):
    gen = _generate_report_impl(req)
    try:
        dp = _render_docx(gen["report"], req.session_id)
        return FileResponse(dp,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            filename=os.path.basename(dp))
    except Exception as e: raise HTTPException(500, f"DOCX failed: {e}")

def _with_regarding_full(fields: Dict[str, Any],
                         prov: Optional[Dict[str, Any]] = None, fire: bool = False) -> Dict[str, Any]:
    """Add `_regarding_full`: the Regarding block exactly as the report prints it.

    The Report Builder seeds its "Regarding" box from the fields it gets here,
    and whatever sits in that box is posted back as header_overrides["regarding"]
    — which BOTH renderers then use VERBATIM (an override must be verbatim, or a
    line the user deleted would come back). The box used to be seeded from
    `_regarding_line`, the AI LEAD SENTENCE ALONE, so every report generated
    through the builder lost the deterministic closing sentence
    "The risk was covered under <Policy Type> and Policy Number <No>." — the
    only bold in the whole report (6.5). Seeding from the SAME composer the
    renderers use puts the screen and the report back in agreement; the <b>
    spans are kept because both renderers read them out of override text.
    """
    # Every Builder seam passes here (/report/prefetch, /report/fields and the
    # _builder_handed baseline): the Builder is handed the STYLED text, the same
    # text _apply_fmt prints, so a casing / soft-wrap fix is never an "edit".
    out = _report_style_fields(dict(fields or {}))
    # a cause phrase a stale cache filled in as the item name ("Due to flood.") is
    # not shown as the affected item (the report never prints it either)
    if is_cause_phrase(out.get("affected_item_name"), out.get("cause_of_loss_short", "")) and str(
            ((prov or {}).get("affected_item_name") or {}).get("source") or "") not in (
                "website_api", "api", "manual"):
        out["affected_item_name"] = ""
    try:
        # the affected-items TABLE the report prints (the Builder edits it as a
        # table; Fire recomposes it in fire_builder_fields)
        from backend.rag import affected_items as _AI
        if not str(out.get(_AI.ROWS_KEY) or "").strip():
            _rows = _AI.rows_from_text(_compose_affected_items(out, False),
                                       lambda ln: bool(_SPEC_HDR_LINE_RE.match(ln)))
            if _rows:
                out[_AI.ROWS_KEY] = _AI.dumps(_rows)
    except Exception as e:
        log.debug("affected items rows skipped: %s", e)
    try:
        # the claim number for THIS policy and, when numbers compete, the
        # candidates the surveyor selects from (surveyor-only, never printed)
        # (Fire ILA: the case record's claim number is displayed -- API display precedence)
        _cn, _cres = report_claim_no(out, prov or {}, {}, api_first=fire)
        out["_claim_resolution"] = json.dumps(_cres, ensure_ascii=False)
        if _cres.get("status") == "conflict":
            out["insurer_claim_no"] = ""      # the surveyor selects; nothing pre-chosen
    except Exception as e:
        log.debug("claim resolution skipped: %s", e)
    try:
        composed = _compose_regarding_v2(out, "")
        if composed and composed.strip():
            out["_regarding_full"] = composed
    except Exception as e:
        log.debug("regarding compose skipped: %s", e)
    return out


@router.post("/report/fields")
async def get_report_fields(req: ReportFieldsRequest):
    from backend.rag.ingestion import IngestionPipeline
    from backend.rag.report_prefetch import precompute_report_assets
    req.department, req.report_type, req.sub_type = _profile_or_409(
        req.session_id, req.department, req.report_type, req.sub_type)
    pipeline = IngestionPipeline(req.session_id)
    prefetch = pipeline.get_report_prefetch(req.department) or {}
    if req.force_refresh:
        prefetch = precompute_report_assets(req.session_id, req.selected_documents,
            department=req.department, report_type=req.report_type, sub_type=req.sub_type)
    if req.use_cached and prefetch.get("status") == "ready":
        _f = _ensure_report_type_narrative(
            req.session_id, prefetch.get("fields", {}), req.report_type,
            req.sub_type, req.department)
        _prov = prefetch.get("field_provenance", {})
        _f = _with_regarding_full(_f, _prov, fire=_fire_dept(req.department))
        if _is_fire_ila(req.department, req.report_type):
            _f = fire_builder_fields(_f, _prov, _case_photos(req.session_id))
        elif _is_fire_fsr(req.department, req.report_type):
            from backend.rag.fire_fsr import builder_fields as _bfsr_fields
            _f = _bfsr_fields(_f, _prov)
        return {"fields":_f,"field_provenance":_prov,"from_cache":True}
    merged = extract_report_fields_with_provenance(req.session_id, req.selected_documents)
    _lf = dict(merged.get("fields", {}) if isinstance(merged, dict) else {})
    # the legacy path's prose passes the same evidence contract before anyone sees it
    _guard_report_narrative(req.session_id, _lf, {}, req.report_type, req.department)
    return {"fields":_with_regarding_full(_lf),"from_cache":False}

@router.get("/report/statement/{session_id}/page")
def statement_source_page(session_id: str, document: str, page: int = 1, dpi: int = 110):
    """A READ for the statement reviewer: one page of a case document rendered as PNG
    from the uploaded file itself (a local render -- no OCR, no provider). The name
    is a bare file name inside this case's own upload folder; nothing else is read."""
    from fastapi.responses import Response
    from backend.rag.ingestion import session_upload_dir
    folder = session_upload_dir(session_id)
    name = os.path.basename(str(document or "").replace("\\", "/"))
    path = os.path.join(folder, name)
    if not name or name.startswith(".") or not os.path.isfile(path):
        raise HTTPException(404, "document not found in this case")
    ext = os.path.splitext(name)[1].lower()
    images = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
    if ext in images:
        if page != 1:
            raise HTTPException(404, "page out of range")
        with open(path, "rb") as fh:
            return Response(fh.read(), media_type=images[ext])
    if ext != ".pdf":
        raise HTTPException(415, "only PDF and image documents can be shown")
    import fitz
    with fitz.open(path) as d:
        if not 1 <= int(page) <= len(d):
            raise HTTPException(404, "page out of range")
        png = d[int(page) - 1].get_pixmap(dpi=max(60, min(int(dpi), 200))).tobytes("png")
    return Response(png, media_type="image/png")


@router.get("/report/profile/{session_id}")
def get_report_profile(session_id: str):
    """The report format the case's own claim record names (RESOLVED), or that the
    surveyor must choose because none fits (CONFIRMATION_REQUIRED). A READ: no
    extraction, no provider call."""
    from backend.api.upload import report_profile_state
    return report_profile_state(session_id)


@router.get("/report/prefetch/{session_id}")
def get_prefetch_status(session_id: str, report_type: str = "",
                        sub_type: str = "",
                        department: str = ""):
    """The case-level prefetch, plus — when a report type is named — the
    occurrence family that belongs to THAT report type.

    `report_type` is what the Report Builder passes. The prefetch blob is
    case-level and deliberately carries no report-type occurrence content, so
    without this the Builder's occurrence box was empty on every ILA while the
    generated PDF had bullets. The asset is resolved and persisted ONCE here
    (see _ensure_report_type_narrative); the renderers then reuse it.
    """
    from backend.rag.ingestion import IngestionPipeline
    prof, state = resolve_report_profile(session_id, department, report_type, sub_type)
    if prof is None:
        # a READ: the case names no format and the request chose none -- say so,
        # never hand back another department's data
        return {"prefetch": {"status": "confirmation_required", "profile": state}}
    department, _rtype, sub_type = prof
    if _is_fire_fsr(department, report_type):
        from backend.rag.report_schema import FIRE_FSR_TEMPLATES
        if sub_type not in FIRE_FSR_TEMPLATES:
            # a READ: a Fire FSR that names no implemented template is never handed a layout
            return {"prefetch": {"status": "unsupported", "profile": {
                "reason": 'Fire FSR template "%s" is not implemented (available: %s)'
                          % (sub_type, ", ".join(FIRE_FSR_TEMPLATES))}}}
    pf = IngestionPipeline(session_id).get_report_prefetch(department) or {"status":"not_started"}
    if pf.get("fields") or pf.get("status") == "ready":
        # whether the case's documents are still the ones this state was built from, and
        # which common narrative sections were written from earlier evidence (a read)
        pf = dict(pf, evidence=evidence_state(session_id, pf),
                  common_narrative_stale=[k for k in str((pf.get("fields") or {}).get(
                      "_common_narrative_stale") or "").split(",") if k])
    if pf.get("fields"):
        _f = pf["fields"]
        _sup: Dict[str, List[str]] = {}
        if report_type and pf.get("status") == "ready":
            # A READ: polled every few seconds by the Report Builder, so it must
            # never pay for anything. It hands back the SAVED narrative asset when
            # there is one; generating it is an explicit action
            # (POST /report/prefetch/{sid}/narrative, or report generation).
            from backend.rag.narrative_guard import prose_keys as _pk
            _pre = {k: _f.get(k) for k in _pk(report_type, department)}
            _f = _ensure_report_type_narrative(session_id, _f, report_type,
                                               sub_type, department, generate=False)
            _state, _why, _sup = narrative_state(session_id, report_type, department, _f)
            for k, old in _pre.items():          # what the evidence contract rejected
                if isinstance(old, str) and old != _f.get(k):
                    _sup.setdefault(k, [])
                    _sup[k] = sorted(set(_sup[k]) | _text_fps(k, [old]))
            from backend.rag.evidence_reconcile import material_conflicts as _mc
            pf = dict(pf, material_conflicts=_mc(_f),
                      narrative_status=_state, narrative_reason=_why,
                      narrative_failure=_generation_failure(session_id, report_type),
                      narrative_keys=list(dict.fromkeys(
                          list(_pk(report_type, department))
                          + list(_narrative_keys(report_type, department)))),
                      narrative_superseded_keys=_saved_superseded_keys(
                          session_id, department, report_type, _sup))
        _f = _with_regarding_full(_f, pf.get("field_provenance") or {},
                                  fire=_fire_dept(department))
        if pf.get("status") == "ready" and _is_fire_ila(department, report_type):
            # SCREEN == REPORT: the Fire editor shows what the report prints.
            _f = fire_builder_fields(_f, pf.get("field_provenance") or {}, _case_photos(session_id))
            _f = _saved_edit_review(session_id, department, report_type, _f,
                                    pf.get("field_provenance") or {}, _sup)
        elif pf.get("status") == "ready" and _is_fire_fsr(department, report_type):
            # SCREEN == REPORT: the Bajaj General Fire FSR editor shows what that report prints
            from backend.rag.fire_fsr import builder_fields as _bfsr_fields
            _f = _bfsr_fields(_f, pf.get("field_provenance") or {})
            _f = _saved_edit_review(session_id, department, report_type, _f,
                                    pf.get("field_provenance") or {}, _sup)
            try:
                # the enclosure list after new evidence (a read: nothing saved) -- a saved untouched
                # suggestion follows the documents now relied upon; the surveyor's own list gains what
                # was relied upon since it was made, named, never an entry they removed
                from backend.db.user_overrides_db import get_overrides as _go3, report_fields as _rf3
                from backend.rag.fire_fsr import enclosure_handover as _ench
                _f, _enc_keys = _ench(_f, _rf3(_go3(session_id) or {}, department, report_type))
                if _enc_keys:
                    # ... and the reconciliation panel names what changed (the notes as handed now)
                    pf = dict(pf, narrative_superseded_keys=sorted(
                        set(pf.get("narrative_superseded_keys") or []) | set(_enc_keys) | {"_coverage_notes"}))
            except Exception as _ehe:
                log.warning("enclosure hand-over skipped: %s", _ehe)
            try:
                # a saved value that is only an autosave of an EARLIER composition (the template's wording
                # or a fact changed since) shows today's value -- never a surveyor edit (a read)
                from backend.db.user_overrides_db import get_overrides as _go4, report_fields as _rf4
                from backend.rag.fire_fsr import stale_autosaves as _bfsr_stale
                _st_keys = _bfsr_stale(_f, _rf4(_go4(session_id) or {}, department, report_type))
                if _st_keys:
                    pf = dict(pf, narrative_superseded_keys=sorted(
                        set(pf.get("narrative_superseded_keys") or []) | set(_st_keys)))
            except Exception as _sae:
                log.warning("stale autosave check skipped: %s", _sae)
            if "material_conflicts" in pf:   # incl. a policy of another insurer than this format's
                from backend.rag.evidence_reconcile import material_conflicts as _mc3
                pf = dict(pf, material_conflicts=_mc3(_f))
            # the policy's insurer beside the one this format prints (a read, never a field: the
            # Builder's notice follows the case's current evidence, never a saved copy)
            from backend.rag import fire_fsr as _BFN
            pf = dict(pf, fsr_insurer=dict(_BFN.insurer_check(_f, pf.get("field_provenance") or {}),
                                           template_insurer=_BFN.INSURER))
        _stale_edits: List[Dict[str, Any]] = []
        if pf.get("status") == "ready" and report_type:
            # the surveyor's edits made against EARLIER evidence: printed as typed, named for review
            _stale_edits = stale_edit_review(session_id, department, report_type, _f,
                                             pf.get("field_provenance") or {})
            if _stale_edits:
                _f = dict(_f, _coverage_notes=_replace_notes(_f.get("_coverage_notes"), (STALE_EDIT_TAG,),
                                                             _stale_edit_notes(_stale_edits)))
            pf = dict(pf, stale_edits=_stale_edits)
        if pf.get("status") == "ready" and _is_fire_ila(department, report_type):
            if "material_conflicts" in pf:   # incl. the API display conflicts
                from backend.rag.evidence_reconcile import material_conflicts as _mc2
                pf = dict(pf, material_conflicts=_mc2(_f))
                # the release review of the handed report (narrative findings, the review of
                # the surveyor's own text, the statement blockers) -- a read, zero AI
                try:
                    from backend.db.user_overrides_db import get_overrides as _go, report_fields as _rf
                    _saved = _rf(_go(session_id) or {}, department, report_type)
                    pf = dict(pf, review_items=fire_review_items(session_id, _f, pf.get("field_provenance") or {},
                                                                 _saved, _case_photos(session_id),
                                                                 stale_edits=_stale_edits),
                              revision_enabled=revision_enabled(), revision_cap_usd=_revision_cap())
                except Exception as _rie:
                    log.warning("release review view skipped: %s", _rie)
        # the language record is the server's own (the review items above name it)
        pf = dict(pf, fields={k: v for k, v in _f.items() if k != FIRE_LANG_REMOVED_KEY})
    return {"prefetch": pf}

def _saved_edit_review(session_id: str, department: str, report_type: str,
                       fields: Dict[str, Any], prov: Dict[str, Any],
                       superseded: Dict[str, List[str]]) -> Dict[str, Any]:
    """Fire ILA Builder read: a narrative section the surveyor SAVED that is a genuine
    edit (it differs from what is handed and is no older model copy) is reviewed as
    generation reviews it -- NARRATIVE_EDIT_REVIEW on the handed _coverage_notes, so the
    reconciliation panel names it. A read: nothing written, nothing generated."""
    try:
        from backend.db.user_overrides_db import get_overrides, report_fields
        from backend.rag.narrative_guard import EDIT_REVIEW_KEYS
        saved = report_fields(get_overrides(session_id) or {}, department, report_type)
        edits = {k: v for k, v in saved.items()
                 if k in EDIT_REVIEW_KEYS and isinstance(v, str) and v.strip()
                 and builder_value_changed(fields.get(k), v)
                 and _fire_fp(v) not in set((superseded or {}).get(k) or ())}
        if not edits:
            return fields
        f2, p2 = dict(fields, **edits), dict(prov or {}, **{k: {"source": "manual"} for k in edits})
        if not _review_fire_edits(session_id, f2, p2):
            return fields
        return dict(fields, _coverage_notes=f2.get("_coverage_notes", ""))
    except Exception as e:
        log.debug("saved narrative edits not reviewed: %s", e)
        return fields


STALE_EDIT_TAG = "MANUAL_EDIT_EVIDENCE_CHANGED"


def stale_edit_review(session_id: str, department: str, report_type: str, fields: Dict[str, Any],
                      prov: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """[{key, label, value, edited_at}] -- the surveyor's GENUINE saved edits (the rule generation
    applies: _apply_builder_edits) made against EARLIER evidence than the derived state now holds
    (their recorded source revision is not the current one). They print as typed -- a surveyor's
    decision is never replaced -- and are named for review. An edit saved before the revision was
    recorded has no known basis and is not named. A read, zero AI."""
    try:
        from backend.db.user_overrides_db import get_overrides, report_fields
        cur = str((fields or {}).get("source_revision") or "")
        state = get_overrides(session_id) or {}
        profile = str(department or "Engineering").strip().casefold() + ":" + str(report_type or "ILA").upper()
        ep = (state.get("field_edit_provenance") or {}).get(profile) or {}
        saved = report_fields(state, department, report_type)
        cand = {k: v for k, v in saved.items()
                if not str(k).startswith("_") and k not in _SERVER_DERIVED_KEYS and str(v or "").strip()
                and isinstance(ep.get(k), dict) and ep[k].get("source_revision")
                and ep[k]["source_revision"] != cur}
        if not (cur and cand):
            return []
        view = dict(fields or {})
        p2 = {k: (dict(v) if isinstance(v, dict) else v) for k, v in (prov or {}).items()}
        typed = _apply_builder_edits(ReportRequest(session_id=session_id, department=department,
                                                   report_type=report_type), view, p2,
                                     dict(cand, _fire_seed=view.get("_fire_seed", "")))
        return [{"key": k, "label": k.replace("_", " ").strip(), "value": str(cand[k]),
                 "edited_at": str(ep[k].get("edited_at") or "")} for k in typed if k in cand]
    except Exception as e:
        log.debug("stale edit review skipped: %s", e)
        return []


def _stale_edit_notes(stale: List[Dict[str, Any]]) -> List[str]:
    return ["%s: %s was edited%s against earlier evidence - the case's documents changed since - it prints as "
            "you typed it - review it against the new documents" % (
                STALE_EDIT_TAG, e["label"], (" on " + e["edited_at"].replace("T", " ")) if e.get("edited_at") else "")
            for e in stale or []]


def _saved_superseded_keys(session_id: str, department: str, report_type: str,
                           superseded: Dict[str, List[str]]) -> List[str]:
    """Keys whose value the Builder SAVED is a superseded model copy (an autosave,
    not the surveyor's text): the Builder shows the current narrative there."""
    if not superseded:
        return []
    try:
        from backend.db.user_overrides_db import get_overrides, report_fields
        saved = report_fields(get_overrides(session_id) or {}, department, report_type)
    except Exception:
        return []
    return sorted(k for k, fps in superseded.items()
                  if isinstance(saved.get(k), str) and _fire_fp(saved[k]) in set(fps))


@router.post("/report/prefetch/{session_id}/narrative")
def prepare_report_narrative(session_id: str, report_type: str = "ILA",
                             sub_type: str = "", department: str = "",
                             regenerate: bool = False):
    """EXPLICIT: make sure the report-type narrative asset exists -- generate it
    once (billed) when nothing reusable is saved, then answer like the GET. A
    second call, or a concurrent one, finds the marked asset and pays nothing."""
    from backend.rag.ingestion import IngestionPipeline
    department, report_type, sub_type = _profile_or_409(session_id, department, report_type, sub_type)
    pf = IngestionPipeline(session_id).get_report_prefetch(department) or {}
    if pf.get("status") == "ready" and pf.get("fields"):
        # the COMMON sections written from earlier evidence (About the Insured ...) are
        # rewritten by this same explicit action, from all the current documents, so the
        # narrative it prepares is wholly fresh (report_prefetch.regenerate_common_narrative)
        from backend.rag.report_prefetch import regenerate_common_narrative
        if regenerate_common_narrative(session_id, department, sub_type):
            pf = IngestionPipeline(session_id).get_report_prefetch(department) or pf
        # `regenerate`: the surveyor's explicit rewrite of a CURRENT narrative (a
        # stale or missing one is written by this call anyway); billed, never a read
        _ensure_report_type_narrative(session_id, pf["fields"], report_type, sub_type,
                                      department, generate=True, regenerate=regenerate)
    return get_prefetch_status(session_id, report_type, sub_type, department)


# ── Fire ILA: ONE controlled AI correction of a failed model-written section ──
_REVISION_SECTION = {"fire_circumstances": "circumstances", "fire_nature_extent": "nature",
                     "fire_observations": "observations", "fire_pp_cause": "cause"}
REVISIONS_KEY = "_narrative_revisions"


class NarrativeRevisionRequest(BaseModel):
    section: str
    authorized: bool = False           # the surveyor's explicit authorisation of THIS attempt
    authorized_by: str = ""
    max_cost_usd: float = 0.0          # the attempt is refused when its estimate exceeds this
    department: str = "Fire"
    report_type: str = "ILA"
    sub_type: str = "Fire"


def revision_enabled() -> bool:
    """FIRE_NARRATIVE_REVISION_ENABLED -- OFF unless set: no automatic AI revision ever."""
    return os.getenv("FIRE_NARRATIVE_REVISION_ENABLED", "false").strip().lower() == "true"


def _revision_cap() -> float:
    try:
        return max(0.0, float(os.getenv("FIRE_NARRATIVE_REVISION_MAX_USD", "0.05")))
    except ValueError:
        return 0.05


def _section_problems(fields: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    """The CRITICAL / MAJOR consistency findings of one section of the handed report."""
    from backend.rag.fire_evidence import _jl
    sec = _REVISION_SECTION.get(key)
    return [f for f in _jl(fields.get("_narrative_consistency"))
            if isinstance(f, dict) and f.get("section") == sec and f.get("severity") in ("critical", "major")]


def _revision_attempts(session_id: str, report_type: str) -> List[Dict[str, Any]]:
    try:
        with open(_narrative_asset_path(session_id, report_type), encoding="utf-8") as f:
            return [r for r in (json.load(f) or {}).get(REVISIONS_KEY) or [] if isinstance(r, dict)]
    except Exception:
        return []


def _revision_validate(session_id: str, fields: Dict[str, Any], prov: Dict[str, Any], key: str,
                       new_text: str, photos: List[str]) -> Tuple[bool, List[str], List[Dict[str, Any]]]:
    """(passes, reasons, findings of the section) -- the revised text through the SAME read-path
    evidence contract and composition as any narrative: the guard must cut nothing (a cut is an
    unsupported claim the revision introduced) and no critical / major finding may remain in
    the section or appear in another. Zero AI."""
    from backend.rag.repo_narrative import fire_revision_post
    f, p = dict(fields), dict(prov or {})
    f[key], p[key] = new_text, {"source": "narrative_revision"}
    before = {k: len(_section_problems(fields, k)) for k in _REVISION_SECTION}
    _guard_report_narrative(session_id, f, p, "ILA", "Fire")
    reasons = []
    if re.sub(r"\s+", " ", str(f.get(key) or "")).strip() != re.sub(r"\s+", " ", fire_revision_post(key, new_text)):
        reasons.append("the evidence guard removed or changed part of the revision (an unsupported claim)")
    handed = fire_builder_fields(f, p, photos)
    after = _section_problems(handed, key)
    if after:
        reasons.append("%d critical / major finding(s) remain in the section" % len(after))
    for k in _REVISION_SECTION:
        if k != key and len(_section_problems(handed, k)) > before[k]:
            reasons.append("the revision added a finding to %s" % k)
    return not reasons, reasons, after


def revise_fire_narrative(session_id: str, req: NarrativeRevisionRequest, call=None) -> Dict[str, Any]:
    """ONE explicit, attributed, cost-capped correction of a Fire ILA section the consistency
    check failed. Refused (409, nothing called) unless revision is enabled, the request is
    authorised by a named person, the section is model-written (never the surveyor's text,
    never the statement), it has a critical / major finding, this exact text was never
    attempted and the estimated cost is within both caps. The reply is kept ONLY when the
    guard and the consistency check pass it; otherwise the original stays and the surveyor
    reviews. Every attempt is recorded with the narrative asset. `call(prompt, max_tokens)`
    is injected by tests; production uses the router (one deep call, ledgered to the case)."""
    from backend.rag.report_contract import diagnostic
    import hashlib

    def refuse(code: str, detail: str, status: int = 409):
        raise HTTPException(status, dict(diagnostic(code, "POST_NARRATIVE", detail=detail,
                                                    confirmation_required=True)))
    dept, rtype, sub = _profile_or_409(session_id, req.department, req.report_type, req.sub_type)
    key = str(req.section or "")
    if not _is_fire_ila(dept, rtype):
        refuse("NARRATIVE_REVISION_UNSUPPORTED", "only a Fire ILA section can be revised this way")
    if not revision_enabled():
        refuse("NARRATIVE_REVISION_DISABLED", "AI revision is off (FIRE_NARRATIVE_REVISION_ENABLED)")
    if not (req.authorized and str(req.authorized_by or "").strip()):
        refuse("NARRATIVE_REVISION_NOT_AUTHORISED", "the attempt needs the surveyor's explicit, named "
               "authorisation", 400)
    if key not in _REVISION_SECTION:
        refuse("NARRATIVE_REVISION_SECTION", "only a model-written narrative section can be revised "
               "(never the statement or a composed section)", 400)
    pf = get_prefetch_status(session_id, rtype, sub, dept)["prefetch"]
    fields, prov = dict(pf.get("fields") or {}), dict(pf.get("field_provenance") or {})
    if pf.get("narrative_status") != "ready" or not str(fields.get(key) or "").strip():
        refuse("NARRATIVE_REVISION_NO_TEXT", "the section has no current model-written text")
    # the surveyor's own text is never rewritten (a saved edit that is not an autosave)
    try:
        from backend.db.user_overrides_db import get_overrides, report_fields
        saved = report_fields(get_overrides(session_id) or {}, dept, rtype).get(key)
        if isinstance(saved, str) and saved.strip() and builder_value_changed(fields.get(key), saved):
            refuse("NARRATIVE_REVISION_SURVEYOR_TEXT", "the section holds the surveyor's own text")
    except HTTPException:
        raise
    except Exception as e:
        log.debug("saved edits not read: %s", e)
    problems = _section_problems(fields, key)
    if not problems:
        refuse("NARRATIVE_REVISION_NOTHING_TO_CORRECT", "the section has no critical / major finding")
    text = str(fields[key])
    tsha = hashlib.sha256(("%s|%s|%s|%s" % (key, re.sub(r"\s+", " ", text).strip(),
                                            fields.get("source_revision") or "",
                                            fields.get(NARRATIVE_ASSET_KEY) or "")).encode("utf-8")).hexdigest()[:16]
    if any(a.get("text_sha") == tsha for a in _revision_attempts(session_id, rtype)):
        refuse("NARRATIVE_REVISION_ALREADY_ATTEMPTED", "this text was already given its one revision attempt")
    from backend.rag import fire_evidence as FE
    from backend.rag.repo_narrative import fire_revision_prompt, fire_revision_post
    pkg = FE._jd(fields.get(FE.PACKAGE_KEY))
    prompt = fire_revision_prompt(key, text, problems, FE.render(pkg, key) if pkg else "")
    max_tokens = 2048
    from backend.llm import router as RT
    model = RT.task_model("deep")
    est = RT.estimate_token_cost(model, len(prompt) // max(1, int(os.getenv("TOKEN_CHARS_PER_TOKEN", "4"))),
                                 0, max_tokens)
    cap = min(float(req.max_cost_usd or 0.0), _revision_cap())
    if est > cap:
        refuse("NARRATIVE_REVISION_OVER_CAP", "estimated cost USD %.4f (%s, %s) exceeds the cap USD %.4f"
               % (est, model, RT.price_basis(model), cap))
    attempt = {"section": key, "text_sha": tsha, "authorized_by": str(req.authorized_by).strip(),
               "at": datetime.now().isoformat(timespec="seconds"), "model": model,
               "estimated_cost_usd": round(est, 6), "cap_usd": cap,
               "problems": [p.get("code") for p in problems]}
    lock_key = (session_id, rtype)
    _nl = _acquire_narrative_lock(lock_key)
    try:
        with _nl:
            from backend.rag.atomic_state import state_lock, write_json
            apath = _narrative_asset_path(session_id, rtype)
            with state_lock(apath):
                # re-read under the lock: one attempt per text, across processes
                if any(a.get("text_sha") == tsha for a in _revision_attempts(session_id, rtype)):
                    refuse("NARRATIVE_REVISION_ALREADY_ATTEMPTED", "this text was already given its one "
                           "revision attempt")
                reply, complete = "", False
                try:
                    if call is not None:
                        reply, complete = str(call(prompt, max_tokens) or ""), True
                    else:
                        from backend.llm.router import call_with_completion, case_scope
                        with case_scope(session_id, "narrative_revision", report_type=rtype):
                            oc = call_with_completion(RT.get_router(), "cached_complete", prompt, cache_context="",
                                                      task="deep", max_tokens=max_tokens)
                        reply, complete = str(oc.text or ""), bool(oc.complete)
                except Exception as e:
                    attempt["error"] = type(e).__name__
                new = fire_revision_post(key, reply) if (complete and reply.strip()) else ""
                ok, reasons, after = (_revision_validate(session_id, fields, prov, key, new, _case_photos(session_id))
                                      if new else (False, ["the provider's reply was empty or incomplete"], problems))
                attempt.update(outcome="applied" if ok else "rejected", reasons=reasons,
                               remaining=[f.get("code") for f in after])
                try:
                    with open(apath, encoding="utf-8") as fh:
                        asset = json.load(fh) or {}
                except Exception:
                    asset = {}
                if not str(asset.get(NARRATIVE_ASSET_KEY) or "").strip():
                    # never a partial asset (a marked asset owns its blanks): the narrative as handed
                    asset.update({k: str(fields[k]) for k in _narrative_keys(rtype, dept)
                                  if str(fields.get(k) or "").strip()},
                                 **{NARRATIVE_ASSET_KEY: str(fields.get(NARRATIVE_ASSET_KEY) or ""),
                                    "source_revision": str(fields.get("source_revision") or "")})
                if ok:
                    attempt["replaced_text"] = text
                    asset[key] = new
                    # the workspace report is read first (_saved_narrative): its copy follows
                    wpath = _workspace_report_path(session_id, rtype)
                    if os.path.exists(wpath):
                        with state_lock(wpath):
                            with open(wpath, encoding="utf-8") as fh:
                                doc = json.load(fh) or {}
                            if isinstance(doc.get("fields"), dict) and key in doc["fields"]:
                                doc["fields"][key] = new
                                write_json(wpath, doc)
                asset[REVISIONS_KEY] = _revision_attempts(session_id, rtype) + [attempt]
                write_json(apath, asset)
    finally:
        _release_narrative_lock(lock_key)
    out = {k: v for k, v in attempt.items() if k != "replaced_text"}
    out["revised_text"] = new if attempt.get("outcome") == "applied" else ""
    return out


@router.post("/report/prefetch/{session_id}/narrative/revise")
def revise_report_narrative(session_id: str, req: NarrativeRevisionRequest):
    """EXPLICIT and billed: ONE controlled correction of a failed Fire ILA section
    (revise_fire_narrative). Off unless FIRE_NARRATIVE_REVISION_ENABLED; never automatic."""
    return revise_fire_narrative(session_id, req)


@router.get("/report/prefetch/{session_id}/plan")
def reextract_plan_view(session_id: str, department: str = "", report_type: str = "ILA", sub_type: str = ""):
    """A READ: what an explicit Re-Extract would re-read, reuse and rewrite, with its estimated
    cost (report_prefetch.reextract_plan) -- no provider call, no OCR, nothing written."""
    from backend.rag.report_prefetch import reextract_plan
    prof, state = resolve_report_profile(session_id, department, report_type, sub_type)
    if prof is None:
        return {"status": "confirmation_required", "profile": state}
    return reextract_plan(session_id, prof[0])


@router.post("/report/prefetch/{session_id}/refresh")
def refresh_prefetch(session_id: str, background_tasks: BackgroundTasks,
                     department: str="", report_type: str="ILA", sub_type: str="",
                     force: bool = False):
    """Start the prefetch for this case.

    U-12: this had no guard at all, so every press — and every UI rerun that
    reached it — queued another full billed extraction+narrative run even when
    the result was already sitting there ready. The in-flight lock only stops
    CONCURRENT runs; a completed one was re-run from scratch. A ready prefetch
    is now returned as-is unless the caller explicitly asks to re-extract
    (`force=true`, which is what the Re-Extract buttons send).
    """
    from backend.rag.report_prefetch import precompute_report_assets
    from backend.rag.ingestion import IngestionPipeline
    # a billed run is never started on a guessed format
    department, report_type, sub_type = _profile_or_409(session_id, department, report_type, sub_type)
    pipe = IngestionPipeline(session_id)
    cur = pipe.get_report_prefetch(department) or {}
    if not force:
        # a ready derived state is reused -- unless the case's documents changed since it
        # was built (a document added, replaced or removed): opening the Builder then
        # re-derives the facts from ALL of them (no paid narrative on a case with a report)
        if cur.get("status") == "ready" and evidence_state(session_id, cur)["status"] != "changed":
            return {"status": "ready", "started": False}
    if cur.get("status") == "ready":
        # marked before this answer: a read between the answer and the run's own start must
        # not hand the Builder the data this run replaces as its result (the previous fields
        # stay readable meanwhile; a failed run restores them as they were)
        pipe.set_report_prefetch(dict(cur, status="running"), profile=department)
    background_tasks.add_task(precompute_report_assets, session_id, None, True, department, report_type, sub_type,
                              "reextract" if force else "open")
    return {"status":"running","started":True}


def evidence_state(session_id: str, prefetch: Dict[str, Any]) -> Dict[str, Any]:
    """{status, changes, documents} -- whether the case's ACTIVE documents are the ones the
    derived state was built from (its `evidence_inventory`): 'current', 'changed' (with the
    documents added / removed / replaced since) or 'unknown' (a state from before the
    inventory was kept). Documents not processed (pending / failed) are listed. A READ."""
    from backend.rag.ingestion import active_documents, inactive_documents, inventory_changes, inventory_of
    now = inventory_of(active_documents(session_id))
    before = (prefetch or {}).get("evidence_inventory")
    ch = inventory_changes(before if isinstance(before, dict) else None, now)
    status = ("unknown" if not isinstance(before, dict) else
              "changed" if any(ch.values()) else "current")
    out = {"status": status, "changes": ch, "documents": len(now),
           "not_processed": inactive_documents(session_id)}
    # A READY state written by an earlier derivation algorithm (its `_derived_version` is not
    # the current one) is treated like changed evidence: the Builder's open re-derives the
    # facts ONCE from the same cached evidence (refresh mode 'open': no OCR, no embedding, no
    # narrative on a case with a report); the new state carries the current stamp, so it never
    # repeats. Manual edits / API values / approvals live outside the prefetch and are kept.
    fields = (prefetch or {}).get("fields")
    if (prefetch or {}).get("status") == "ready" and isinstance(fields, dict) and fields:
        from backend.rag.derived_version import STAMP_KEY, current_version
        held = str(fields.get(STAMP_KEY) or "")
        if held != current_version():
            out["status"] = "changed"
            out["derivation"] = {"stale": True, "held": held, "current": current_version()}
    return out

@router.post("/report/jobs/start")
def start_report_job(req: ReportJobStartRequest, background_tasks: BackgroundTasks):
    output = (req.output_format or "pdf").lower()
    if output not in {"pdf","docx","json"}: raise HTTPException(400,"output_format: pdf/docx/json")
    _r = req.request
    _r.department, _r.report_type, _r.sub_type = _profile_or_409(
        _r.session_id, _r.department, _r.report_type, _r.sub_type)
    _expire_stale(req.request.session_id)
    for j in list_report_jobs_by_session(req.request.session_id, limit=20):
        if j.get("output_format")==output and j.get("status") in {"queued","running"}:
            return {"job_id":j.get("id"),"status":j.get("status"),"message":"Job in progress",
                    "status_url":f"/api/report/jobs/{j.get('id')}"}
    jid = uuid.uuid4().hex
    cleanup_report_jobs(max_age_seconds=int(os.getenv("REPORT_JOBS_TTL_SEC","86400")))
    _set_job(jid,{"id":jid,"status":"queued","created_at":datetime.utcnow().isoformat(),
                  "session_id":req.request.session_id,"output_format":output})
    background_tasks.add_task(_execute_job, jid, req.request.model_dump(), output)
    return {"job_id":jid,"status":"queued","status_url":f"/api/report/jobs/{jid}",
            "download_url":f"/api/report/jobs/{jid}/download"}

@router.get("/report/jobs/{job_id}")
def get_job(job_id: str):
    j = _get_job(job_id)
    if not j: raise HTTPException(404,"Not found")
    return j

@router.get("/report/jobs/{job_id}/download")
def download_job(job_id: str):
    j = _get_job(job_id)
    if not j: raise HTTPException(404,"Job not found")
    if j.get("status") != "completed": raise HTTPException(409, f"Job is {j.get('status')}")
    art = j.get("artifact_path")
    if not art or not os.path.exists(art): raise HTTPException(404,"Artifact file not found")
    mime  = j.get("mime_type","application/octet-stream")
    fname = j.get("file_name") or os.path.basename(art)
    def _iter():
        with open(art,"rb") as f:
            while chunk := f.read(65536): yield chunk
    return StreamingResponse(_iter(), media_type=mime,
        headers={"Content-Disposition":f'attachment; filename="{fname}"',
                 "Content-Length":str(os.path.getsize(art))})

@router.get("/report/jobs/session/{session_id}")
def get_session_jobs(session_id: str):
    return {"jobs":list_report_jobs_by_session(session_id, limit=50)}

@router.get("/report/schema")
def get_schema_info():
    from backend.rag.report_schema import CATEGORY_TREE
    return {"categories":CATEGORY_TREE}


# ── v23-final-v5: Field cache endpoints ──
# When website user edits a field, frontend POSTs to /api/report/cache/{ref_no}/field
# to update the cache so next time they switch FSR↔ILA the edit is reflected.

@router.get("/report/cache/{ref_no}")
def get_field_cache(ref_no: str):
    """Inspect cached fields for a ref_no. Returns empty dict if no cache."""
    from backend.rag.field_cache import (
        load_common_fields, has_cache, get_cached_report_types,
    )
    if not has_cache(ref_no):
        return {"ref_no": ref_no, "exists": False, "common_fields": {}, "report_types": []}
    return {
        "ref_no": ref_no,
        "exists": True,
        "common_fields": load_common_fields(ref_no),
        "report_types": get_cached_report_types(ref_no),
    }


class _FieldUpdateRequest(BaseModel):
    key: str
    value: Any = None


@router.post("/report/cache/{ref_no}/field")
def update_field_cache(ref_no: str, req: _FieldUpdateRequest):
    """Update a single cached field. Called when user edits a field on the website."""
    from backend.rag.field_cache import update_field
    ok = update_field(ref_no, req.key, req.value)
    if not ok:
        raise HTTPException(400, "Cache update failed")
    return {"status": "ok", "ref_no": ref_no, "key": req.key}


class _FieldBatchRequest(BaseModel):
    updates: Dict[str, Any]


@router.post("/report/cache/{ref_no}/batch")
def update_field_cache_batch(ref_no: str, req: _FieldBatchRequest):
    """Batch update cached fields. Use this for bulk website edits."""
    from backend.rag.field_cache import update_fields_batch
    ok = update_fields_batch(ref_no, req.updates)
    if not ok:
        raise HTTPException(400, "Cache batch update failed")
    return {"status": "ok", "ref_no": ref_no, "updated": len(req.updates)}


def _execute_job(jid, req_dict, output_format):
    started = time.time()
    try:
        _update_job(jid, status="running", started_at=datetime.utcnow().isoformat())
        req = ReportRequest(**req_dict)
        gen = _generate_report_impl(req)
        rpt = gen["report"]
        if output_format == "pdf":
            art  = _render_pdf(rpt, req.session_id)
            mime = "application/pdf"
        elif output_format == "docx":
            art  = _render_docx(rpt, req.session_id)
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:
            art  = gen.get("saved_to","")
            mime = "application/json"
        _update_job(jid, status="completed", completed_at=datetime.utcnow().isoformat(),
                    elapsed_s=round(time.time()-started,2), artifact_path=art, mime_type=mime,
                    file_name=os.path.basename(art), download_url=f"/api/report/jobs/{jid}/download")
    except Exception as e:
        _update_job(jid, status="failed", completed_at=datetime.utcnow().isoformat(),
                    elapsed_s=round(time.time()-started,2), error=str(e))
        log.error("Job %s failed: %s", jid, e)
