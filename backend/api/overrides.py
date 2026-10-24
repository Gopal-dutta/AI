"""
overrides.py — API endpoints for user report customizations
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.db.user_overrides_db import (
    get_overrides,
    save_overrides,
    patch_overrides,
    clear_overrides,
)

router = APIRouter()


def _case_department(session_id: str, department: Optional[str] = None) -> str:
    """Resolve override profile from explicit request or labeled case state."""
    if str(department or "").strip():
        return str(department).strip()
    try:
        from backend.rag.ingestion import IngestionPipeline
        meta = IngestionPipeline(session_id)._load_meta()
        saved = meta.get("report_prefetch") or {}
        if isinstance(saved, dict) and str(saved.get("department") or "").strip():
            return str(saved["department"]).strip()
    except Exception:
        pass
    return "Engineering"


def _extracted_fields(session_id: str, department: Optional[str] = None) -> Dict[str, Any]:
    """Fields the pipeline itself produced for this session (prefetch result)."""
    try:
        from backend.rag.ingestion import IngestionPipeline
        pf = IngestionPipeline(session_id).get_report_prefetch(
            _case_department(session_id, department)) or {}
        return pf.get("fields") or {}
    except Exception:
        return {}


def _edit_provenance(session_id: str, profile: str, edits: Dict[str, Any],
                     extracted: Dict[str, Any]) -> Dict[str, Any]:
    """Each saved value's provenance, with the EVIDENCE it was edited against: the derived
    state's source revision when the value was first saved, carried forward while it stays
    the same (a later autosave of it is no new edit). An unchanged value saved before this
    record existed keeps an unknown basis -- never stamped as made against today's evidence.
    The report then names an edit made against earlier evidence for review (never replaces
    it: report.stale_edit_review)."""
    from datetime import datetime
    state = get_overrides(session_id) or {}
    prev_vals = (state.get("report_field_overrides") or {}).get(profile) or {}
    prev_ep = (state.get("field_edit_provenance") or {}).get(profile) or {}
    rev = str((extracted or {}).get("source_revision") or "")
    now = datetime.now().isoformat(timespec="seconds")
    out = {}
    for k, v in (edits or {}).items():
        p = {"source": "manual", "original_value": (extracted or {}).get(k), "value": v}
        old = prev_ep.get(k) if isinstance(prev_ep.get(k), dict) else {}
        if k in prev_vals and str(prev_vals.get(k)) == str(v):
            for a in ("source_revision", "edited_at"):
                if old.get(a):
                    p[a] = old[a]
        elif rev:
            p.update(source_revision=rev, edited_at=now)
        out[k] = p
    return out


class OverrideSaveRequest(BaseModel):
    # Additive context field: old clients remain Engineering-compatible, while
    # Fire report clients can never accidentally compare against Engineering
    # prefetch fields.
    department: Optional[str] = None
    report_type: Optional[str] = None
    field_overrides: Optional[Dict[str, Any]] = None
    custom_fields: Optional[Dict[str, list]] = None
    custom_sections: Optional[list] = None
    hidden_sections: Optional[list] = None
    photos: Optional[list] = None
    header_overrides: Optional[Dict[str, str]] = None
    # P6: clause review state. Persisted with everything else so a Streamlit
    # rerun, a page revisit, or a PDF/DOCX download never erases it.
    clause_candidates: Optional[list] = None
    clause_selections: Optional[list] = None


@router.get("/overrides/{session_id}")
async def get_overrides_endpoint(session_id: str, department: Optional[str] = None,
                                 report_type: Optional[str] = None) -> Dict[str, Any]:
    """Return current override state for a session."""
    try:
        state = get_overrides(session_id)
        if report_type:
            from backend.db.user_overrides_db import report_fields
            state['field_overrides'] = report_fields(state, department, report_type)
        return {"ok": True, "overrides": state}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/overrides/{session_id}")
async def save_overrides_endpoint(session_id: str, req: OverrideSaveRequest) -> Dict[str, Any]:
    """Partial update — only provided fields are patched.

    When field_overrides are saved, we also remember each (insured, field) →
    value pair in field_memory so future workspaces with the same insured can
    auto-fill these fields. This is the real "learning over time" feature.
    """
    try:
        patch = {k: v for k, v in req.dict().items()
                 if v is not None and k not in ("department", "report_type")}

        # The UI posts the WHOLE field set on every save, so without this the
        # entire extraction gets stored as "user overrides" — which sit at the
        # TOP of the priority chain and therefore freeze the report forever,
        # including any bad OCR. An override equal to what extraction already
        # produced is a no-op by definition, so drop it and let the pipeline
        # keep supplying that field. Genuine edits (different value) are kept.
        extracted = _extracted_fields(session_id, req.department)
        if patch.get("field_overrides") and extracted:
            patch["field_overrides"] = {
                k: v for k, v in patch["field_overrides"].items()
                if not (k in extracted and str(extracted[k]).strip() == str(v).strip())
            }

        if req.report_type and 'field_overrides' in patch:
            profile = _case_department(session_id, req.department).casefold() + ':' + req.report_type.upper()
            edits = patch.pop('field_overrides')
            patch['report_field_overrides'] = {profile: edits}
            patch['field_edit_provenance'] = {profile: _edit_provenance(session_id, profile, edits, extracted)}
        updated = patch_overrides(session_id, patch)

        # Remember user's field edits keyed by insured company name
        if req.field_overrides:
            try:
                from backend.rag.field_memory import remember
                # Find the insured name from current overrides or live extraction
                insured_name = (
                    req.field_overrides.get("insured")
                    or updated.get("field_overrides", {}).get("insured")
                    or ""
                )
                if not insured_name:
                    # Fall back to extracted insured from the prefetch
                    try:
                        from backend.rag.ingestion import IngestionPipeline
                        pf = IngestionPipeline(session_id).get_report_prefetch(
                            _case_department(session_id, req.department)) or {}
                        insured_name = (pf.get("fields") or {}).get("insured", "")
                    except Exception:
                        insured_name = ""
                # The UI posts the WHOLE field set, not just what the user
                # touched. Remember only values that actually differ from what
                # extraction produced — otherwise machine output (including bad
                # OCR) gets learned as a "user correction" and then re-injected
                # into every future case for the same insured.
                if insured_name:
                    for fk, fv in req.field_overrides.items():
                        if fv is None or not str(fv).strip():
                            continue
                        prev = extracted.get(fk)
                        if prev is not None and str(prev).strip() == str(fv).strip():
                            continue   # unchanged — not a correction
                        remember(insured_name, fk, str(fv))
            except Exception:
                pass  # Memory is best-effort; never fail the save

        return {"ok": True, "overrides": updated}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/overrides/{session_id}/replace")
async def replace_overrides_endpoint(session_id: str, req: OverrideSaveRequest) -> Dict[str, Any]:
    """Full replace — useful for explicit state sync from frontend."""
    try:
        data = {k: v if v is not None else [] if k.endswith("sections") or k == "photos" else {}
                for k, v in req.dict().items() if k != "department"}
        save_overrides(session_id, data)
        return {"ok": True, "overrides": get_overrides(session_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class ClauseSelectRequest(BaseModel):
    """Select one clause-review candidate for insertion into the report.

    Selecting does NOT consume the candidate — it stays in the dropdown and may
    be selected again (P6 requirement), so this only appends to
    clause_selections.
    """
    candidate_index: int
    list: Optional[str] = None
    name: Optional[str] = None


@router.get("/overrides/{session_id}/clauses")
async def get_clause_review(session_id: str, department: Optional[str] = None) -> Dict[str, Any]:
    """Clause-review state for this case: candidates the catalogue could not
    confirm, plus the surveyor's selections in insertion order.

    Candidates are seeded from the prefetch (`_clause_candidates`, written by
    repo_fill._apply_policy_structure) the first time they are asked for, then
    persisted — so returning to the case restores the same dropdown.
    """
    try:
        state = get_overrides(session_id)
        cands = list(state.get("clause_candidates") or [])
        # U-11: this used to seed only when the stored list was EMPTY, so a
        # re-extraction that produced new candidates could never reach the
        # dropdown. Merge instead: anything extraction now offers is added,
        # nothing already stored is removed (a candidate stays available after
        # being selected — selecting appends, it does not consume).
        import json as _json
        raw = (_extracted_fields(session_id, department) or {}).get("_clause_candidates")
        if raw:
            try:
                parsed = _json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                parsed = None
            if isinstance(parsed, list) and parsed:
                def _ck(c):
                    return (str(c.get("list") or ""),
                            " ".join(str(c.get("name") or "").split()).lower(),
                            str(c.get("amount") or ""))
                have = {_ck(c) for c in cands if isinstance(c, dict)}
                added = []
                for c in parsed:
                    if not isinstance(c, dict):
                        continue
                    k = _ck(c)
                    if k in have:
                        continue
                    have.add(k)
                    added.append(c)
                if added:
                    cands = cands + added
                    patch_overrides(session_id, {"clause_candidates": cands})
        return {"ok": True,
                "candidates": cands,
                "selections": list(state.get("clause_selections") or [])}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/overrides/{session_id}/clauses/select")
async def select_clause(session_id: str, req: ClauseSelectRequest) -> Dict[str, Any]:
    """Append one candidate to the report's clause selections.

    The candidate is NOT removed from the candidate list — the same one may be
    inserted more than once, and the dropdown must still offer it next time.
    """
    try:
        state = get_overrides(session_id)
        cands = list(state.get("clause_candidates") or [])
        if not (0 <= req.candidate_index < len(cands)):
            raise HTTPException(status_code=400, detail="candidate_index out of range")
        cand = cands[req.candidate_index]
        sels = list(state.get("clause_selections") or [])
        _row = {
            "candidate_index": req.candidate_index,
            "list": req.list or cand.get("list") or "clauses",
            "name": req.name or cand.get("name") or "",
            "wording": cand.get("wording") or cand.get("name") or "",
            "source_file": cand.get("source_file", ""),
            "match_status": cand.get("match_status", "unmatched"),
            "order": len(sels) + 1,
        }
        # 35.5 — a Sum Insured pick carries the row's own serial, value and
        # place in the schedule, so the report can put it back exactly where
        # the policy had it instead of re-deriving it.
        if _row["list"] == "sum_insured":
            for _k in ("sl_no", "amount", "level", "section", "value_kind"):
                _row[_k] = cand.get(_k, "")
        sels.append(_row)
        patch_overrides(session_id, {"clause_selections": sels})
        return {"ok": True, "selections": sels, "candidates": cands}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/overrides/{session_id}/clauses/select/{order}")
async def unselect_clause(session_id: str, order: int) -> Dict[str, Any]:
    """Remove one selection by its insertion order. Candidates are untouched."""
    try:
        state = get_overrides(session_id)
        sels = [s for s in (state.get("clause_selections") or [])
                if int(s.get("order") or 0) != int(order)]
        for i, s in enumerate(sels, 1):
            s["order"] = i
        patch_overrides(session_id, {"clause_selections": sels})
        return {"ok": True, "selections": sels}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/overrides/{session_id}")
async def clear_overrides_endpoint(session_id: str) -> Dict[str, Any]:
    """Clear all overrides for a session."""
    try:
        clear_overrides(session_id)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
