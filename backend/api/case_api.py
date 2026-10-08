"""case_api.py — AKG Website API Integration
Fetches case data from AKG's website API (http://akg1.itinfras.in).
Two endpoints:
  1) /api/case/lookup   — resolve job number or caseId → full case summary
  2) /api/case/list     — list all cases (for autocomplete/search)

The summary data is saved as a JSON file in the workspace folder so the
report prefetch can merge it with AI-extracted fields.
"""
from __future__ import annotations
import json, logging, os, re, time
from typing import Any, Dict, Optional

import requests as http_requests
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.env_loader import load_project_env
from backend.rag.report_text import canonical_party, split_party

load_project_env()
router = APIRouter()
log = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────
AKG_API_DEFAULT = "http://akg1.itinfras.in"


def _api_base() -> str:
    """Website API root, read at call time so an .env edit only needs a restart.

    Tolerates a pasted browser/swagger URL: quotes, trailing slashes and a
    trailing /swagger/... or /api/... path are stripped, scheme added if absent.
    """
    raw = (os.getenv("AKG_WEBSITE_API") or "").strip().strip('"').strip("'")
    if not raw:
        raw = AKG_API_DEFAULT
    if not raw.startswith(("http://", "https://")):
        raw = "http://" + raw
    raw = re.sub(r"/(swagger|api)(/.*)?$", "", raw.rstrip("/"), flags=re.I)
    return raw.rstrip("/")


def _api_timeout() -> int:
    try:
        return int(os.getenv("AKG_API_TIMEOUT", "10"))
    except ValueError:
        return 10
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _upload_base():
    base = os.getenv("UPLOAD_DIR", "./storage/uploads")
    if not os.path.isabs(base):
        base = os.path.join(PROJECT_ROOT, base)
    return base


def _workspace_dir(session_id: str) -> str:
    from backend.rag.ingestion import sanitize_id
    path = os.path.join(_upload_base(), sanitize_id(session_id))
    os.makedirs(path, exist_ok=True)
    return path


def _api_fields_path(session_id: str) -> str:
    """Path to JSON file storing website API field data for this workspace."""
    return os.path.join(_workspace_dir(session_id), "_api_fields.json")


# ── Internal helpers ──────────────────────────────────────────────────────────

# The dashboard list is the WHOLE case directory — thousands of rows, and it
# changes slowly. One /case/lookup fetched it twice (once to resolve the job
# number, once to read the insurer name), and /case/list fetched it again on
# every frontend refresh. Cached for AKG_CASES_TTL_SEC; an empty/failed
# response is never cached, so a transient outage does not stick.
_cases_cache: dict = {"ts": 0.0, "rows": []}
_cases_lock = __import__("threading").Lock()


def _cases_ttl() -> int:
    try:
        return int(os.getenv("AKG_CASES_TTL_SEC", "120"))
    except ValueError:
        return 120


def _fetch_all_cases(force: bool = False, strict: bool = False) -> list:
    """GET /api/dashboard/cases — returns list of all case summaries.

    strict=True re-raises an upstream failure (network, non-2xx, malformed or
    non-list JSON) so a caller can tell "website unreachable" from "no such
    case"; otherwise a failure is logged and returns [].
    """
    with _cases_lock:
        if (not force and _cases_cache["rows"]
                and time.time() - _cases_cache["ts"] < _cases_ttl()):
            return _cases_cache["rows"]
    try:
        r = http_requests.get(f"{_api_base()}/api/dashboard/cases", timeout=_api_timeout())
        r.raise_for_status()
        rows = r.json()
        if not isinstance(rows, list):
            raise ValueError(f"expected a JSON list, got {type(rows).__name__}")
    except Exception as e:
        log.warning("Failed to fetch cases list: %s", e)
        if strict:
            raise
        return []
    if isinstance(rows, list) and rows:
        with _cases_lock:
            _cases_cache["rows"] = rows
            _cases_cache["ts"] = time.time()
        return rows
    return rows if isinstance(rows, list) else []


def _fetch_case_summary(case_id: int) -> dict:
    """GET /api/case/summary/{caseId} — returns detailed case summary."""
    try:
        r = http_requests.get(f"{_api_base()}/api/case/summary/{case_id}", timeout=_api_timeout())
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.warning("Failed to fetch case summary for %s: %s", case_id, e)
        return {}


def _norm_job(s: str) -> str:
    """Normalise a job number for comparison: AKG_DL_25-26_00155 -> AKG/DL/25-26/155."""
    s = re.sub(r"[\_\s.]+", "/", (s or "").strip().upper())
    s = re.sub(r"/+", "/", s).strip("/")
    # drop leading zeros in every all-digit segment so 00155 == 155
    return "/".join(re.sub(r"^0+(?=\d)", "", p) if p.isdigit() else p for p in s.split("/"))


def _resolve_case_id(input_str: str) -> Optional[int]:
    """
    Resolve user input (job number or case ID) to a numeric caseId.
    Accepts, in decreasing order of confidence:
      - Pure number:        "155"                  -> caseId 155
      - Full job number:    "AKG/DL/25-26/00155", "akg_dl_25-26_155"
      - Year + serial:      "25-26/00155", "25-26 155"
      - Serial only:        "00155"  (only if it matches exactly one case)
    """
    raw = (input_str or "").strip()
    if not raw:
        return None

    # An EXPLICIT caseId ("caseid 1234", "case id: 1234", "#1234") is the raw API id.
    m = re.match(r"^(?:case\s*-?\s*id\s*[:#=]?|#)\s*(\d+)$", raw, re.I)
    if m:
        return int(m.group(1))

    # A bare number is FIRST a job-number suffix ("01234" is the serial of
    # AKG/XX/YY-YY/01234, never caseId 1234). It is a raw caseId only when no job
    # number ends in it -- and never when written with a leading zero.
    if re.match(r"^\d+$", raw):
        cases = _fetch_all_cases(strict=True)
        serial = raw.lstrip("0") or "0"
        hits = _serial_hits(cases, serial)
        if len(hits) == 1:
            return hits[0].get("caseId")
        if len(hits) > 1:
            raise AmbiguousCase(raw, hits)
        if raw.startswith("0"):
            return None
        return int(raw)

    cases = _fetch_all_cases(strict=True)
    if not cases:
        return None

    want = _norm_job(raw)

    # 1) exact match on the normalised job number
    for c in cases:
        if _norm_job(c.get("jobNumber", "")) == want:
            return c.get("caseId")

    # 2) year-range + serial (e.g. "25-26/155") — unique across the dashboard
    ym = re.search(r"(\d{2}\s*-\s*\d{2})\D+(\d{1,5})\s*$", want)
    if ym:
        year = re.sub(r"\s+", "", ym.group(1))
        serial = ym.group(2).lstrip("0") or "0"
        for c in cases:
            jn = _norm_job(c.get("jobNumber", ""))
            m = re.search(r"(\d{2}-\d{2})/(\d{1,5})$", jn)
            if m and m.group(1) == year and m.group(2).lstrip("0") == serial:
                return c.get("caseId")

    # 3) serial only — accept ONLY when it is unambiguous (the same serial
    #    repeats every financial year, so a blind first-hit picks a random year)
    sm = re.search(r"(\d{3,5})\s*$", want)
    if sm:
        hits = _serial_hits(cases, sm.group(1).lstrip("0") or "0")
        if len(hits) == 1:
            return hits[0].get("caseId")
        if hits:
            raise AmbiguousCase(input_str, hits)
    return _probe_unlisted_case(want, cases)


class AmbiguousCase(Exception):
    """More than one job number matches the input: the user must choose."""

    def __init__(self, raw: str, hits: list):
        super().__init__(raw)
        self.raw = raw
        self.choices = [{"case_id": c.get("caseId"), "job_no": c.get("jobNumber", "")}
                        for c in hits]


def _serial_hits(cases: list, serial: str) -> list:
    """Cases whose job number's final serial equals `serial` (leading zeros ignored)."""
    out = []
    for c in cases or []:
        m = re.search(r"(\d{1,5})$", _norm_job(c.get("jobNumber", "")))
        if m and (m.group(1).lstrip("0") or "0") == serial:
            out.append(c)
    return out


def _probe_unlisted_case(want: str, cases: list) -> Optional[int]:
    """The dashboard list omits some cases (e.g. caseId 6530 / AKG/MB/26-27/03986
    while its neighbours are listed). Serials and caseIds advance together, so
    estimate the caseId from the nearest listed serial of the same year and probe
    /case/summary. Accepted ONLY on an exact job-number match — never a guess."""
    m = re.search(r"(\d{2}-\d{2})/(\d{1,5})$", want)
    if not m:
        return None
    year, serial = m.group(1), int(m.group(2))
    best = None
    for c in cases:
        cm = re.search(r"(\d{2}-\d{2})/(\d{1,5})$", _norm_job(c.get("jobNumber", "")))
        if cm and cm.group(1) == year and isinstance(c.get("caseId"), int):
            d = abs(int(cm.group(2)) - serial)
            if best is None or d < best[0]:
                best = (d, c["caseId"] + serial - int(cm.group(2)))
    if best is None or best[0] > 50:
        return None
    guess = best[1]
    for cid in (guess, guess - 1, guess + 1, guess - 2, guess + 2):  # ponytail: +-2 window, widen if ids drift
        if cid > 0 and _norm_job(_fetch_case_summary(cid).get("jobNo") or "") == want:
            log.info("Case %s not in dashboard list; resolved by probe to caseId %s", want, cid)
            return cid
    return None


def _find_dashboard_case(case_id: int) -> dict:
    """Find a specific case dict in /api/dashboard/cases by caseId.
    Returns the matching case entry from the list, or empty dict.
    Used to source the canonical insurer NAME (the list endpoint has a cleaner
    insurer name than the detailed summary endpoint).
    """
    try:
        cases = _fetch_all_cases()
        for c in cases:
            if c.get("caseId") == case_id:
                return c
    except Exception as e:
        log.warning("Failed to find dashboard case %s: %s", case_id, e)
    return {}


def _map_api_to_report_fields(summary: dict, dashboard_case: Optional[dict] = None) -> Dict[str, str]:
    """
    Map AKG website API response → report builder field keys.
    Only non-empty values are included.

    Args:
        summary: response from /api/case/summary/{id}
        dashboard_case: matching entry from /api/dashboard/cases (optional).
            Used to source the canonical INSURER NAME (cleaner than summary).
            Address still comes from documents / AI extraction.
    """
    mapped: Dict[str, str] = {}
    dashboard_case = dashboard_case or {}

    def _set(key: str, val: Any):
        v = str(val or "").strip()
        if v and v.lower() not in ("null", "none", "n/a", "na", ""):
            mapped[key] = v

    # ── Insured Name + Address (combined, one above another) ──
    # The legal name ends at its legal form: a combined insuredName ("X Ltd.
    # Plot 4, ...") is split there and the rest joins the address. The address
    # is insuredAddress and nothing else -- never the loss address, which is
    # wherever the loss happened or was surveyed (a repairer's workshop, a
    # warehouse). With no insuredAddress, the documents supply the address.
    insured_name = (summary.get("insuredName") or "").strip()
    insured_addr = (summary.get("insuredAddress") or "").strip()
    if insured_name:
        _set("insured", canonical_party(
            insured_name + ("\n" + insured_addr if insured_addr else "")))

    # ── Insurer Name (NAME ONLY) ──
    # Per requirement: source the insurer NAME from /api/dashboard/cases entry
    # (cleaner than the per-case summary). Address is left for AI/documents to fill.
    # Try common field names found in the dashboard list response.
    insurer_name = ""
    for k in ("insurerName", "insurerCompanyName", "insurer", "insurerCompany",
              "insurerNameDisplay", "insurerShortName"):
        v = (dashboard_case.get(k) or "").strip()
        if v:
            insurer_name = v
            break

    # Fall back to summary if dashboard doesn't have a name
    if not insurer_name:
        insurer_name = (summary.get("insurerName") or "").strip()

    if insurer_name:
        # Clean "HDFC/HDFC ERGO – Noida Sector 64 Branch" → "HDFC ERGO General Insurance Company Limited"
        if "/" in insurer_name:
            parts_slash = insurer_name.split("/", 1)
            insurer_name = max(parts_slash, key=len).strip()
        # Remove branch/office suffix
        insurer_name = re.sub(r"\s*[–-]\s*\w[\w\s]*(?:Branch|Office|Division).*$", "", insurer_name, flags=re.I).strip()
        # Cut at the legal form -- what follows it here is city / state /
        # branch information, not the address (insAdd or the documents give that).
        insurer_name = split_party(insurer_name)[0]

        # v23: Try insAdd from summary API for insurer address
        ins_add = (summary.get("insAdd") or "").strip()
        if ins_add and len(ins_add) > 10:
            _set("insurer", insurer_name + "\n" + ins_add)
        else:
            # Address will be extracted from policy doc by report_prefetch.py
            _set("insurer", insurer_name)

    # ── Reference Number / Job Number ──
    _set("ref_no", summary.get("jobNo"))

    # ── Date of Appointment = intimationDate (legacy internal name) ──
    _set("date_of_appointment", summary.get("intimationDate"))
    # ── Date of Intimation = intimationDate (authoritative, clearly named) ──
    # Same API field, kept under its own key so the ILA 14-day delay rule reads
    # a Date of Intimation and not an appointment date: `date_of_appointment`
    # can be re-derived or rejected downstream (_validate_date_of_appointment)
    # while this one stays the API's intimation date.
    _set("date_of_intimation", summary.get("intimationDate"))

    # ── Policy Number ──
    _set("policy_no", summary.get("policyNo"))

    # ── Type of Policy ──
    _set("type_of_policy", summary.get("policyType"))

    # ── Policy Period: "From {from} To {to}" ──
    policy_from = (summary.get("policyFrom") or "").strip()
    policy_to = (summary.get("policyTo") or "").strip()
    if policy_from and policy_to:
        _set("policy_period", f"From {policy_from} To {policy_to}")
    elif policy_from:
        _set("policy_period", f"From {policy_from}")

    # ── Insurer Claim Number = insuranceClaimNo ──
    _set("insurer_claim_no", summary.get("insuranceClaimNo"))

    # ── Appointed By = intematePerson(intemateContactNo) + intemateEmail ──
    # Try both old and new API field names for compatibility
    intimator_name = (summary.get("intematePerson") or summary.get("intimatorName") or "").strip()
    intimator_email = (summary.get("intemateEmail") or summary.get("intimatorEmail") or "").strip()
    intimator_phone = (summary.get("intemateContactNo") or "").strip()
    if intimator_name:
        appt_val = f"Mr. {intimator_name}" if not intimator_name.startswith(("Mr.", "Ms.", "Mrs.", "Dr.")) else intimator_name
        if intimator_phone:
            appt_val += f" ({intimator_phone})"
        if intimator_email:
            appt_val += f"\nVide: {intimator_email}"
        _set("appointed_by", appt_val)

    # ── Date of Survey ──
    _set("date_of_survey", summary.get("surveyDate"))

    # ── Insured Claim Number ──
    _set("insured_claim_no", summary.get("insuredClaimNo"))

    # ── Held in presence of = lossContactPerson (lossMobile) ──
    contact = (summary.get("lossContactPerson") or "").strip()
    mobile = (summary.get("lossMobile") or "").strip()
    if contact:
        presence = contact
        if mobile:
            presence += f" ({mobile})"
        _set("held_in_presence_of", presence)

    # ── Location of Loss = lossAddress ──
    _set("location_of_loss", summary.get("lossAddress"))

    # ── Date of Loss ──
    _set("date_of_loss", summary.get("dateLoss"))

    # ── Intimated Loss Amount = estimatedLoss ──
    est = summary.get("estimatedLoss")
    if est:
        try:
            val = float(str(est).replace(",", ""))
            if val > 0:
                _set("md_intimated_loss", f"{val:,.2f}")
        except (ValueError, TypeError):
            _set("md_intimated_loss", str(est))

    # ── Cause of Loss (brief) ──
    _set("cause_of_loss_brief", summary.get("causeLoss"))

    # ── Fire ILA inputs the fields above do not carry ──
    # The intimating person's name as the API gives it. `appointed_by` above
    # prefixes "Mr." to the same value, which invents a gender; the Fire ILA's
    # eyewitness line quotes the name alone. lorDate is the Status line's date.
    _set("intimate_person", summary.get("intematePerson") or summary.get("intimatorName"))
    _set("lor_date", summary.get("lorDate"))

    # ── Internal metadata (not rendered but used for logic) ──
    _set("_api_claim_type", summary.get("claimType"))
    _set("_api_owner", summary.get("ownerName"))
    _set("_api_assignee", summary.get("assigneeDetails"))

    return mapped


def _save_api_fields(session_id: str, fields: dict, summary: dict):
    """Save API fields + raw summary to workspace JSON file."""
    data = {
        "source": "akg_website_api",
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "case_id": summary.get("claimId", ""),
        "job_no": summary.get("jobNo", ""),
        "mapped_fields": fields,
        "raw_summary": summary,
    }
    path = _api_fields_path(session_id)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    log.info("Saved API fields for %s → %s (%d fields)", session_id, path, len(fields))


def load_api_fields(session_id: str) -> Dict[str, str]:
    """Load previously saved API fields for a workspace. Returns empty dict if none."""
    path = _api_fields_path(session_id)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("mapped_fields", {})
    except Exception:
        return {}


def load_api_raw_summary(session_id: str) -> dict:
    """Load raw API summary for a workspace."""
    path = _api_fields_path(session_id)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("raw_summary", {})
    except Exception:
        return {}


# ── API Endpoints ─────────────────────────────────────────────────────────────

class CaseLookupRequest(BaseModel):
    input: str  # job number or caseId
    session_id: str = "my_workspace"


@router.post("/case/lookup")
def case_lookup(req: CaseLookupRequest):
    """
    Resolve job number or caseId → fetch case summary → save to workspace.
    Returns the mapped fields + suggested workspace name.
    """
    try:
        case_id = _resolve_case_id(req.input)
    except AmbiguousCase as amb:
        return {"ok": False, "ambiguous": True, "choices": amb.choices,
                "detail": "More than one case matches '%s': %s. Enter the full job number."
                          % (amb.raw, ", ".join(c["job_no"] for c in amb.choices))}
    except http_requests.Timeout:
        raise HTTPException(504, "Website API timed out while fetching the case list")
    except Exception as e:
        raise HTTPException(502, f"Website API unavailable while fetching the case list: {type(e).__name__}")
    if case_id is None:
        raise HTTPException(404, f"Could not find case for input: {req.input}")

    summary = _fetch_case_summary(case_id)
    if not summary:
        raise HTTPException(502, f"Website API returned empty for caseId={case_id}")

    # Fetch the matching entry from /api/dashboard/cases (insurer name comes from here)
    dashboard_case = _find_dashboard_case(case_id)

    # Map to report fields
    fields = _map_api_to_report_fields(summary, dashboard_case=dashboard_case)

    # Determine workspace name from job number
    job_no = str(summary.get("jobNo") or "").strip()
    workspace_name = req.session_id
    if job_no:
        # "AKG/DL/25-26/00155" → "AKG_DL_25-26_00155"
        workspace_name = re.sub(r"[/\\]", "_", job_no).strip()

    # Save to workspace
    _save_api_fields(workspace_name, fields, summary)

    return {
        "ok": True,
        "case_id": case_id,
        "job_no": job_no,
        "workspace_name": workspace_name,
        "fields": fields,
        "field_count": len(fields),
    }


@router.get("/case/list")
def case_list():
    """Return all cases from the AKG website dashboard API."""
    cases = _fetch_all_cases()
    return {"cases": cases, "count": len(cases)}


@router.get("/case/fields/{session_id}")
def get_api_fields(session_id: str):
    """Get previously saved API fields for a workspace."""
    fields = load_api_fields(session_id)
    # Also load raw summary for job_number and case_id
    raw = load_api_raw_summary(session_id)
    job_no = raw.get("jobNo", "") if raw else ""
    case_id = raw.get("claimId", "") if raw else ""
    # If no raw summary, try from the _api_fields.json wrapper
    if not job_no:
        path = _api_fields_path(session_id)
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                job_no = data.get("job_no", "")
                case_id = data.get("case_id", "")
            except Exception:
                pass
    has_fields = bool(fields)
    return {
        "ok": has_fields,
        "fields": fields,
        "count": len(fields),
        "job_number": job_no,
        "case_id": case_id,
    }
