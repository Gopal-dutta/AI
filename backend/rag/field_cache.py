"""
backend/rag/field_cache.py
v23-final-v5: Cross-report-type field cache keyed by AKG ref number.

When user generates a report (FSR or ILA) → save all extracted fields as JSON.
When user later generates the OTHER report type for the same case → reload
the cached fields for the common fields list. Only generate report-type-specific
fields fresh.

Common fields (saved + reused across FSR ↔ ILA):
- Section 1: insured, insurer (name + address)
- Section 2: policy_no, policy_period, policy_type, sum_insured, policy_excess
- Section 3: appointed_by, date_of_appointment
- Section 4: date_of_loss, location_of_loss, affected_item_name, item_description
- Section 5: project_details (capacity, commissioning_date, risk_location etc.)
- Section 6: security_arrangement_name, security_guards, cctv_detail
- Section 7: survey_particulars (date_of_survey, place_held_at etc.)
- Section 8: preamble
- Section 9 occurrence/observation is NOT common — see REPORT_SPECIFIC_FIELDS
- regarding (header line), insureds_claim, about_the_insured

Cost: zero (no AI calls). Just JSON disk read/write.
"""
from __future__ import annotations
import os
import json
import logging
import hashlib
import re
from functools import wraps
from backend.rag.atomic_state import state_lock, write_json
from datetime import datetime
from typing import Dict, Any, Optional, List

log = logging.getLogger(__name__)

# Storage directory — sibling to generated_reports
def _cache_dir() -> str:
    d = os.getenv("FIELD_CACHE_DIR", "")
    if not d:
        # Default: ./storage/field_cache/
        d = os.path.join(
            os.getenv("REPORTS_DIR", "./storage/generated_reports"),
            "..", "field_cache"
        )
    if not os.path.isabs(d):
        # Resolve relative to project root
        try:
            from backend.api.report import PROJECT_ROOT
            d = os.path.join(PROJECT_ROOT, d)
        except ImportError:
            d = os.path.abspath(d)
    os.makedirs(d, exist_ok=True)
    return d


def _safe_ref(ref_no: str) -> str:
    """Convert ref_no like 'AKG/DL/25-26/00050' to safe filename."""
    if not ref_no:
        return ""
    identity = ref_no.strip()
    return re.sub(r'[^A-Za-z0-9_.-]', '_', identity)[:80] + '-' + hashlib.sha256(identity.encode()).hexdigest()[:24]


def _path_for(ref_no: str) -> str:
    safe = _safe_ref(ref_no)
    if not safe:
        return ""
    directory = _cache_dir()
    path = os.path.join(directory, f"{safe}.json")
    if not os.path.exists(path):
        # Read old caches only when their embedded, unsanitized identity is an
        # exact match. This preserves existing edits without reopening collisions.
        legacy_name = ref_no.strip().replace('/', '_').replace('\\', '_').replace(' ', '_')
        if re.fullmatch(r'[A-Za-z0-9_.-]+', legacy_name):
            legacy = os.path.join(directory, legacy_name+'.json')
            try:
                with open(legacy, encoding='utf-8') as stream:
                    record = json.load(stream)
                if isinstance(record, dict) and record.get('ref_no') == ref_no:
                    return legacy
            except (OSError, ValueError):
                pass
    return path


def _transaction(fn):
    @wraps(fn)
    def locked(ref_no, *args, **kwargs):
        if not ref_no:
            return fn(ref_no, *args, **kwargs)
        with state_lock(_path_for(ref_no)):
            return fn(ref_no, *args, **kwargs)
    return locked


# ── COMMON FIELDS (shared between FSR ↔ ILA) ──
# These fields are extracted once, cached, and reused regardless of report type.
COMMON_FIELDS = {
    # Header / Section 1 — Insured Detail
    "regarding", "insured", "insurer", "about_the_insured", "insureds_claim",
    # Section 2 — Policy Particulars
    "policy_no", "type_of_policy", "policy_period", "item_si", "policy_excess",
    "sum_insured_md_fire", "sum_insured_md_mb", "sum_insured_bi_fire", "sum_insured_bi_mb",
    "sum_insured_item", "sum_insured_total", "sum_insured_loi",
    "clauses", "warranties", "conditions", "exclusions", "covers",
    "insurer_claim_no", "insured_claim_no",
    # Section 3 — Appointment Detail
    "appointed_by", "date_of_appointment",
    # Section 4 — Loss Details
    "date_of_loss", "location_of_loss", "affected_item_name",
    "item_description", "item_make", "item_model", "item_serial", "item_yom",
    "item_quantity", "item_length", "item_rating",
    # Section 5 — Project Details (Solar / WTG / Erection variants)
    "insureds_business", "solar_project_capacity", "solar_commissioning_date",
    "solar_risk_location", "wtg_total_capacity", "wtg_commissioning_date",
    "wtg_location", "wtg_insured_business",
    "erection_principal", "erection_contractor", "erection_project_location",
    "erection_project_period", "risk_location",
    "is_different_than_intended",
    # Section 6 — Security Detail
    "security_arrangement_name", "security_guards", "cctv_detail",
    # Section 7 — Survey Particulars
    "date_of_survey", "held_in_presence_of", "place_held_at", "reason_of_delay",
    # Section 8 — Preamble (mostly same; report-type differs slightly in opening line)
    "preamble",
    # The remaining repo_narrative outputs. Same content whatever report type is
    # asked for, so caching them stops a second report type paying to rewrite
    # what the first one already produced.
    "affected_items_specification", "page1_survey_brief", "project_description",
}

# ── REPORT-TYPE-SPECIFIC FIELDS (never shared between ILA and FSR) ──
# The occurrence/observation family. An ILA's observation and an FSR's
# Observation & Findings are deliberately different documents written from the
# same evidence, so one must never be served as the other. These live ONLY in
# `by_report_type[<TYPE>]` and are read back with load_report_type_fields().
REPORT_SPECIFIC_FIELDS = {
    "source_revision",
    "incident_in_brief", "cause_of_loss", "nature_extent_of_damage",
    "our_observations", "observation_and_findings", "ila_occurrence",
    # The Fire ILA's own narrative (repo_narrative, on demand). It belongs to
    # the Fire ILA only and is never served to another report as common data.
    "fire_circumstances", "fire_eyewitness", "fire_nature_extent",
    "fire_observations", "fire_pp_cause", "fire_semantic", "fire_statement",
    # CONSTRUCTION and NEWSPAPER CUTTING / POLICE REPORT, with their located-facts records
    "fire_construction", "fire_newspaper_police_report",
    "fire_construction_facts", "fire_newspaper_police_facts",
    # The report-type narrative asset's completion marker (api/report.py
    # NARRATIVE_ASSET_KEY): stored and read WITH that report type's narrative.
    "narrative_asset",
    # The Bajaj General Fire FSR's own narrative entries and record (fire_fsr)
    "fsr_nature_of_business", "fsr_water_level", "fsr_water_level_facts",
}
# ...and every Bajaj General Fire FSR Builder field (its derived rows and the surveyor's manual
# assessment): never common data a cache could serve to another report -- or bring back after
# the surveyor cleared it
from backend.rag.fire_fsr import DERIVED_KEYS as _BFSR_DERIVED, MANUAL_KEYS as _BFSR_MANUAL  # noqa: E402
REPORT_SPECIFIC_FIELDS |= set(_BFSR_DERIVED) | set(_BFSR_MANUAL)


def evidence_basis(ref_no: str) -> Dict[str, str]:
    """{digest, updated}: the evidence-inventory digest the cached fields were saved from
    ('' for a record written before the digest was kept) and when. A read."""
    path = _path_for(ref_no) if ref_no else ""
    if not path or not os.path.exists(path):
        return {"digest": "", "updated": ""}
    try:
        with open(path, "r", encoding="utf-8") as f:
            record = json.load(f) or {}
    except (OSError, ValueError):
        return {"digest": "", "updated": ""}
    return {"digest": str(record.get("evidence_digest") or ""),
            "updated": str(record.get("common_saved_at") or record.get("last_updated") or "")}


@_transaction
def save_fields(ref_no: str, report_type: str, fields: Dict[str, Any],
                prov: Optional[Dict[str, Any]] = None, evidence_digest: str = "") -> bool:
    """Save fields to cache. Merges with any existing cached data for this ref_no.
    Newer values OVERWRITE older ones (so website edits update the cache).
    `evidence_digest`: the digest of the documents these fields were derived from
    (ingestion.inventory_digest) -- a later prefetch reuses them only while the case
    still holds the same documents.
    """
    if not ref_no:
        log.debug("save_fields: no ref_no, skipping cache")
        return False
    path = _path_for(ref_no)
    if not path:
        return False
    try:
        existing: Dict[str, Any] = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    existing = json.load(f) or {}
            except (json.JSONDecodeError, OSError) as e:
                log.warning("Cache read failed for %s: %s — overwriting", ref_no, e)
                existing = {}

        # Build merged record
        record = existing if isinstance(existing, dict) else {}
        record.setdefault("ref_no", ref_no)
        record["last_report_type"] = report_type
        record["last_updated"] = datetime.utcnow().isoformat()
        if any(k in COMMON_FIELDS for k in fields):
            # the common fields saved NOW describe this evidence: its digest (unknown,
            # i.e. "", when the caller cannot name it) and the time they were saved -- a
            # later save of report-type narrative alone moves neither
            record["evidence_digest"] = evidence_digest or ""
            record["common_saved_at"] = record["last_updated"]
        record.setdefault("created_at", record.get("last_updated"))

        # Per-report-type field snapshot (full fields for FSR + full fields for ILA stored separately)
        record.setdefault("by_report_type", {})
        # Strip any internal _api_ keys and None values
        clean_fields = {k: v for k, v in fields.items()
                        if not k.startswith("_") and v not in (None, "")}
        record["by_report_type"][report_type] = clean_fields

        # Merged COMMON fields (newest wins)
        record.setdefault("common_fields", {})
        # An explicit blank is a deletion, not permission to resurrect an old
        # common value when another report type is opened.
        for k, v in fields.items():
            if k in COMMON_FIELDS and v in (None, ""):
                record["common_fields"].pop(k, None)
        for k, v in clean_fields.items():
            if k in COMMON_FIELDS and v not in (None, ""):
                record["common_fields"][k] = v

        if prov:
            record.setdefault("provenance", {})
            record["provenance"][report_type] = {
                k: pv for k, pv in prov.items() if not k.startswith("_")
            }

        write_json(path, record)
        log.info("Field cache saved for %s (%s): %d common, %d total %s fields",
                 ref_no, report_type, len(record["common_fields"]),
                 len(clean_fields), report_type)
        return True
    except Exception as e:
        log.warning("save_fields failed for %s: %s", ref_no, e)
        return False


def load_common_fields(ref_no: str) -> Dict[str, str]:
    """Load cached COMMON fields for a ref_no. Returns empty dict if no cache.
    Use this to skip re-extraction when generating the OTHER report type."""
    if not ref_no:
        return {}
    path = _path_for(ref_no)
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            record = json.load(f) or {}
        cf = record.get("common_fields", {})
        if not isinstance(cf, dict):
            return {}
        # Return only string values, filter None/empty. REPORT_SPECIFIC_FIELDS
        # are filtered on READ as well as write: a cache written before the
        # split still holds an occurrence value under common_fields, and
        # serving it would hand one report type the other's observation.
        return {k: str(v) for k, v in cf.items()
                if k not in REPORT_SPECIFIC_FIELDS
                and v not in (None, "") and isinstance(v, (str, int, float))}
    except Exception as e:
        log.warning("load_common_fields failed for %s: %s", ref_no, e)
        return {}


def load_report_type_fields(ref_no: str, report_type: str) -> Dict[str, str]:
    """Load the REPORT-TYPE-SPECIFIC fields cached for this ref_no + type.

    Returns only REPORT_SPECIFIC_FIELDS from `by_report_type[<TYPE>]`, so an
    ILA can never be served the FSR's observation and vice versa.
    """
    if not ref_no or not report_type:
        return {}
    path = _path_for(ref_no)
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            record = json.load(f) or {}
        snap = (record.get("by_report_type") or {}).get(report_type) or {}
        if not isinstance(snap, dict):
            return {}
        return {k: str(v) for k, v in snap.items()
                if k in REPORT_SPECIFIC_FIELDS and v not in (None, "")
                and isinstance(v, (str, int, float))}
    except Exception as e:
        log.warning("load_report_type_fields failed for %s: %s", ref_no, e)
        return {}


@_transaction
def update_field(ref_no: str, key: str, value: Any) -> bool:
    """Single-field update (called when user edits a field on the website).
    Updates the common_fields cache so the next report-type generation uses it.
    """
    if not ref_no or not key:
        return False
    path = _path_for(ref_no)
    if not path:
        return False
    try:
        record: Dict[str, Any] = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    record = json.load(f) or {}
            except (json.JSONDecodeError, OSError):
                record = {}
        if not isinstance(record, dict):
            record = {}
        record.setdefault("ref_no", ref_no)
        record["last_updated"] = datetime.utcnow().isoformat()
        record.setdefault("common_fields", {})
        if key in COMMON_FIELDS:
            if value in (None, ""):
                record["common_fields"].pop(key, None)
            else:
                record["common_fields"][key] = value
        # Also update in every report-type snapshot — EXCEPT a
        # report-type-specific key, which belongs to one report only.
        record.setdefault("by_report_type", {})
        _snaps = ({} if key in REPORT_SPECIFIC_FIELDS
                  else record["by_report_type"])
        for rt, snap in _snaps.items():
            if isinstance(snap, dict):
                if value in (None, ""):
                    snap.pop(key, None)
                else:
                    snap[key] = value
        write_json(path, record)
        return True
    except Exception as e:
        log.warning("update_field failed for %s/%s: %s", ref_no, key, e)
        return False


@_transaction
def update_fields_batch(ref_no: str, updates: Dict[str, Any]) -> bool:
    """Batch update — efficient when user saves multiple field edits at once."""
    if not ref_no or not updates:
        return False
    path = _path_for(ref_no)
    if not path:
        return False
    try:
        record: Dict[str, Any] = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    record = json.load(f) or {}
            except (json.JSONDecodeError, OSError):
                record = {}
        if not isinstance(record, dict):
            record = {}
        record.setdefault("ref_no", ref_no)
        record["last_updated"] = datetime.utcnow().isoformat()
        record.setdefault("common_fields", {})
        record.setdefault("by_report_type", {})
        for k, v in updates.items():
            if k in COMMON_FIELDS:
                if v in (None, ""):
                    record["common_fields"].pop(k, None)
                else:
                    record["common_fields"][k] = v
            # Also propagate to all report-type snapshots — never for a
            # report-type-specific key.
            if k in REPORT_SPECIFIC_FIELDS:
                continue
            for rt, snap in record["by_report_type"].items():
                if isinstance(snap, dict):
                    if v in (None, ""):
                        snap.pop(k, None)
                    else:
                        snap[k] = v
        write_json(path, record)
        log.info("Batch updated %d fields for %s", len(updates), ref_no)
        return True
    except Exception as e:
        log.warning("update_fields_batch failed for %s: %s", ref_no, e)
        return False


@_transaction
def refresh_stale_values(ref_no: str, replacements: Dict[str, List],
                         drop_keys: Optional[List[str]] = None) -> int:
    """Called when a document was RE-extracted because its source text changed
    (e.g. an OCR fix). Cached values that are verbatim equal to the OLD
    extraction are stale copies of it — swap them for the new value (or drop
    them so the repo filler refills). Values that differ (API, user edits)
    are never touched, so the priority chain is preserved.

    replacements: {field_key: [(old_value, new_value_or_None), ...]}
    drop_keys:    keys to delete outright — AI narrative written from the OLD
                  document text. There is no way to match it verbatim against
                  an extracted value, and prose derived from wrong OCR is worse
                  than paying for one regeneration.
    Returns number of values refreshed.
    """
    if not ref_no or not (replacements or drop_keys):
        return 0
    path = _path_for(ref_no)
    if not path or not os.path.exists(path):
        return 0
    try:
        with open(path, "r", encoding="utf-8") as f:
            record = json.load(f) or {}
        if not isinstance(record, dict):
            return 0

        def _swap(d: Dict[str, Any], provenance: Dict[str, Any]) -> int:
            n = 0
            protected = {k for k, v in provenance.items() if isinstance(v, dict)
                         and v.get('source') in ('manual', 'user', 'user_saved', 'website_api', 'api')}
            for k in (drop_keys or []):
                if k in protected:
                    continue
                if d.pop(k, None) is not None:
                    n += 1
            for k, pairs in (replacements or {}).items():
                if k in protected:
                    continue
                cur = d.get(k)
                if not isinstance(cur, str):
                    continue
                for old, new in pairs:
                    if isinstance(old, str) and cur.strip() == old.strip():
                        if isinstance(new, str) and new.strip():
                            d[k] = new
                        else:
                            d.pop(k, None)
                        n += 1
                        break
            return n

        provenance = record.get('provenance') or {}
        common_prov = provenance.get(record.get('last_report_type'), {})
        changed = _swap(record.get("common_fields") or {}, common_prov)
        for rt, snap in (record.get("by_report_type") or {}).items():
            if isinstance(snap, dict):
                changed += _swap(snap, provenance.get(rt, {}))
        if changed:
            record["last_updated"] = datetime.utcnow().isoformat()
            write_json(path, record)
            log.info("Field cache: refreshed %d stale value(s) for %s", changed, ref_no)
        return changed
    except Exception as e:
        log.warning("refresh_stale_values failed for %s: %s", ref_no, e)
        return 0


def has_cache(ref_no: str) -> bool:
    """Check if a cache exists for this ref_no."""
    if not ref_no:
        return False
    path = _path_for(ref_no)
    return bool(path and os.path.exists(path))


def get_cached_report_types(ref_no: str) -> List[str]:
    """Return list of report types already cached for this ref_no."""
    if not ref_no:
        return []
    path = _path_for(ref_no)
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            record = json.load(f) or {}
        return list(record.get("by_report_type", {}).keys())
    except Exception:
        return []


@_transaction
def clear_cache(ref_no: str) -> bool:
    """U-4: delete the cached fields for a ref_no.

    The field cache is keyed by ref_no, not by session, so it survived
    `DELETE /workspace/{sid}` — clear a case, fix the documents, re-upload, and
    the OLD values were re-injected at priority 1b before extraction ever ran.
    Returns True if a cache file was removed.
    """
    if not ref_no:
        return False
    path = _path_for(ref_no)
    if not path or not os.path.exists(path):
        return False
    try:
        os.remove(path)
        log.info("Field cache cleared for %s", ref_no)
        return True
    except Exception as e:
        log.warning("clear_cache failed for %s: %s", ref_no, e)
        return False
