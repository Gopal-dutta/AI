"""Field memory — per-insured learning of user corrections.

Real learning, not a fake "AI training" claim. When the user edits a field in
the UI and saves the report, that edit is stored under
(insured_company_name, field_key). Next time the same insured comes up in any
new workspace, the saved value is suggested before the LLM/regex extraction
runs (so the user doesn't have to fix the same thing twice).

Implementation: SQLite table in the existing storage/chat.db. Idempotent —
re-running migrations is safe.

Public API:
  remember(insured_name, field_key, value)
  recall(insured_name, field_key) -> Optional[str]
  recall_all(insured_name) -> Dict[field_key, value]
  forget(insured_name, field_key)
"""
from __future__ import annotations
import os, re, time, sqlite3, logging
from typing import Optional, Dict

log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# P0-F (2026-09-06) — memory is an ALLOWLIST, not a blacklist.
#
# This store is keyed by the INSURED COMPANY, so anything in it is offered to
# every future case for that company. A blacklist fails open: every field key
# nobody thought to list — si_ai_rows, policy_clauses, type_of_policy,
# sum_insured, co_insurance_rows, the project keys, the fsr_* assessment keys,
# every key added later — leaked case, project and policy specifics from one
# claim into the next. The insured's identity is stable; the claim, the site,
# the policy and the loss are not.
#
# Only a fact that is TRUE OF THE COMPANY ITSELF, independent of any claim, may
# be remembered. Everything else is case data and is never stored or served.
_STABLE_INSURED_FIELDS = {
    # who the insured is
    "insured", "insured_name_only", "insured_address",
    # how to reach them — the same across their claims
    "insured_contact", "insured_contact_person", "insured_representative",
    "insured_email", "insured_phone", "insured_mobile",
    # registration identity
    "insured_gstin", "gstin", "insured_pan", "insured_cin",
    # what the company does (not what this project is)
    "nature_of_business", "business_activity", "trade",
}


def is_rememberable(field_key: str) -> bool:
    """True only for a fact about the COMPANY, not about a claim.

    Everything else — dates, amounts, policy terms, project details, survey
    particulars, narrative, sum insured, clauses — belongs to one case and must
    never be re-served to another case just because the insured's name matches.
    """
    k = str(field_key or "")
    return bool(k) and not k.startswith("_") and k in _STABLE_INSURED_FIELDS


# Kept for reference and as a second, redundant stop. The allowlist above is
# what actually decides; every key here is outside it anyway.
_NEVER_REMEMBER = {
    "date_of_loss", "date_of_appointment", "date_of_survey",
    "akg_ref", "insurer_claim_no", "policy_no", "incident_in_brief",
    "our_observations", "cause_of_loss", "md_intimated_loss",
    "preliminary_reserve", "deductible_excess", "policy_period",
    "place_held_at", "held_in_presence_of", "location_of_loss",
    "affected_item_name", "affected_item_spec",
    # Per-site / per-loss observations recorded in the JIR — they describe THIS
    # inspection, not a durable fact about the insured company.
    "security_guards", "cctv_detail", "security_arrangement_name",
    "nature_and_extent", "observation_and_findings", "preamble",
    "reason_of_delay", "insureds_claim",
}


def _db_path() -> str:
    base = os.getenv("STORAGE_DIR", "./storage")
    if not os.path.isabs(base):
        try:
            from backend.rag.ingestion import PROJECT_ROOT
            base = os.path.join(PROJECT_ROOT, base)
        except Exception:
            base = os.path.abspath(base)
    return os.path.join(base, "chat.db")


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_db_path(), timeout=10)
    c.execute("""
        CREATE TABLE IF NOT EXISTS field_memory (
            insured_key TEXT NOT NULL,
            field_key   TEXT NOT NULL,
            value       TEXT NOT NULL,
            updated_ts  REAL NOT NULL,
            edit_count  INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (insured_key, field_key)
        )
    """)
    c.commit()
    return c


def _normalize_insured(insured_name: str) -> str:
    """Reduce 'M/s. Solar Edge Power and Energy Pvt Ltd.\\nGut No. 133...'
    to 'solar edge power and energy' so different formattings of the same
    company map to the same memory key.
    """
    if not insured_name:
        return ""
    # Take first line only (drop address)
    n = insured_name.split("\n")[0].strip()
    # Strip M/s. prefix
    n = re.sub(r"^M/s\.?\s+", "", n, flags=re.I)
    # Strip company suffixes
    n = re.sub(
        r"\s*(?:private\s+limited|pvt\.?\s*ltd\.?|p\.?\s*ltd\.?|ltd\.?|limited|"
        r"\(p\)\s*ltd\.?|llp|company)\.?\s*$",
        "", n, flags=re.I)
    # Lowercase, collapse whitespace
    n = re.sub(r"\s+", " ", n).strip().lower()
    return n


def remember(insured_name: str, field_key: str, value: str) -> None:
    """Save (insured_company, field) → value. No-op for blacklisted fields
    or empty values.
    """
    # Internal plumbing keys (_api_*, _label_*, _amount_discrepancies, ...) are
    # machine state for one case, never a durable fact about the insured.
    if not field_key or field_key.startswith("_"):
        return
    if not is_rememberable(field_key):
        return
    if not value or not str(value).strip():
        return
    ikey = _normalize_insured(insured_name)
    if not ikey or len(ikey) < 3:
        return
    try:
        c = _conn()
        c.execute(
            "INSERT INTO field_memory (insured_key, field_key, value, updated_ts, edit_count) "
            "VALUES (?,?,?,?,1) "
            "ON CONFLICT(insured_key, field_key) DO UPDATE SET "
            "value=excluded.value, updated_ts=excluded.updated_ts, "
            "edit_count=field_memory.edit_count+1",
            (ikey, field_key, str(value).strip(), time.time()))
        c.commit()
        c.close()
    except Exception as e:
        log.debug("field_memory.remember failed: %s", e)


def recall(insured_name: str, field_key: str) -> Optional[str]:
    if not is_rememberable(field_key):
        return None
    ikey = _normalize_insured(insured_name)
    if not ikey:
        return None
    try:
        c = _conn()
        cur = c.execute(
            "SELECT value FROM field_memory WHERE insured_key=? AND field_key=?",
            (ikey, field_key))
        r = cur.fetchone()
        c.close()
        return r[0] if r else None
    except Exception as e:
        log.debug("field_memory.recall failed: %s", e)
        return None


def recall_all(insured_name: str) -> Dict[str, str]:
    ikey = _normalize_insured(insured_name)
    if not ikey:
        return {}
    try:
        c = _conn()
        cur = c.execute(
            "SELECT field_key, value FROM field_memory WHERE insured_key=?", (ikey,))
        # Enforced on READ as well as write, so rows stored before this
        # allowlist existed stop being served without deleting anyone's real
        # corrections.
        out = {k: v for (k, v) in cur.fetchall() if is_rememberable(k)}
        c.close()
        return out
    except Exception as e:
        log.debug("field_memory.recall_all failed: %s", e)
        return {}


def forget(insured_name: str, field_key: str) -> None:
    ikey = _normalize_insured(insured_name)
    if not ikey:
        return
    try:
        c = _conn()
        c.execute(
            "DELETE FROM field_memory WHERE insured_key=? AND field_key=?",
            (ikey, field_key))
        c.commit()
        c.close()
    except Exception:
        pass


def apply_memory(fields: Dict[str, str]) -> Dict[str, str]:
    """Layer remembered values on top of extracted fields. Memory has LOWER
    priority than fresh extraction — if the LLM/regex found a value, it stays.
    Memory only fills genuinely empty fields.
    """
    insured = fields.get("insured", "")
    if not insured:
        return fields
    remembered = recall_all(insured)
    if not remembered:
        return fields
    filled = 0
    for k, v in remembered.items():
        # Blacklist is enforced on READ too, not only on write — rows learned
        # before a key was blacklisted (or learned from a bad extraction) must
        # not keep leaking into new cases.
        if not is_rememberable(k):
            continue
        cur = fields.get(k, "")
        if not cur or str(cur).strip().lower() in ("", "n/a", "na", "none", "awaited"):
            fields[k] = v
            filled += 1
    if filled:
        log.info("field_memory: filled %d fields for insured '%s' from memory",
                 filled, _normalize_insured(insured)[:40])
    return fields
