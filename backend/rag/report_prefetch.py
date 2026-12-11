# report_prefetch.py — AKG AI ClaimBrain v12.1
# FIXES:
#   - Skip LLM for fields already found by regex (saves 2-3 mins)
#   - Insured: post-process to add address from regex scan
#   - Insurer: post-process to combine name+address from OCR
#   - Project capacity: append "MW" if just a number
#   - Policy period: handle "Mid-\nnight" split
#   - Garbage char removal on all values
from __future__ import annotations
from backend import strict_runtime as SR
import json, logging, os, re, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

# Canonical report text: English, one money format, one list model. Applied at
# the field write choke point (_clean) so the report DATA is canonical, not
# only its rendering.
from backend.rag.report_text import (canonical_report_text, fmt_money,
                                     MD_UNDERSCORE_RE as _MD_UNDERSCORE_RE,
                                     space_number_units as _space_number_units)

# One in-flight precompute per case/profile (see precompute_report_assets).
_PREFETCH_LOCKS: Dict[Tuple[str, str], threading.Lock] = {}
# Guards the lock TABLE (not the work): sweeping an entry while another
# thread is between its own setdefault and acquire would hand the two
# threads two different locks for the same case.
_LOCK_REGISTRY = threading.Lock()

log = logging.getLogger(__name__)
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

_AMOUNT_KEYS = {"sum_insured_table","sum_insured_md_fire","sum_insured_md_mb",
                "sum_insured_bi_fire","sum_insured_bi_mb","md_intimated_loss",
                "preliminary_reserve","deductible_excess","erection_contract_value"}
_NAME_KEYS = {"insured","insurer"}
_GARBAGE_CHARS = re.compile(r"[■□▪▫●○◆◇\x00-\x08\x0b\x0c\x0e-\x1f]")
_GARBAGE_TEXT = re.compile(
    r"policy\s*wordings?|in\s*consideration\s*of|herein\s*after\s*called|"
    r"terms\s*and\s*conditions|loss\s*minimization|salvaging\s*etc|"
    r"as\s*per\s*standard\s*industrial", re.I)


def _ordinal(n: int) -> str:
    if 11 <= (n % 100) <= 13:
        return f"{n}th"
    last = n % 10
    if last == 1:
        return f"{n}st"
    if last == 2:
        return f"{n}nd"
    if last == 3:
        return f"{n}rd"
    return f"{n}th"


def _report_count_dir(session_id: str) -> str:
    base = os.path.join(PROJECT_ROOT, "storage", "report_count", session_id)
    os.makedirs(base, exist_ok=True)
    return base


def _load_counts(path: str) -> Dict[str, int]:
    data = {"total": 0, "ILA": 0, "FSR": 0}
    if not os.path.exists(path):
        return data
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or "=" not in line:
                    continue
                k, v = [p.strip() for p in line.split("=", 1)]
                if k in data:
                    data[k] = int(v)
    except Exception:
        return {"total": 0, "ILA": 0, "FSR": 0}
    return data


def _save_counts(path: str, data: Dict[str, int]) -> None:
    lines = [
        f"total={data.get('total', 0)}",
        f"ILA={data.get('ILA', 0)}",
        f"FSR={data.get('FSR', 0)}",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _record_extraction_event(
    session_id: str,
    report_type: str,
    sub_type: str,
    department: str,
    selected_docs: Optional[List[str]],
    include_observation: bool,
) -> None:
    base = _report_count_dir(session_id)
    counts_path = os.path.join(base, "counts.txt")
    data = _load_counts(counts_path)

    total = int(data.get("total", 0)) + 1
    rt = (report_type or "ILA").upper()
    if rt not in ("ILA", "FSR"):
        rt = "ILA"
    data["total"] = total
    data[rt] = int(data.get(rt, 0)) + 1
    _save_counts(counts_path, data)

    label = _ordinal(total)
    event_name = f"{label} extract" if total == 1 else f"re extract -{label}"
    stamp = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    docs = ", ".join(selected_docs or [])

    event_line = (
        f"{stamp} | {rt} | {event_name} | total={total} | "
        f"department={department} | sub_type={sub_type} | include_observation={include_observation} | "
        f"selected_docs={docs}"
    )
    events_path = os.path.join(base, "events.txt")
    with open(events_path, "a", encoding="utf-8") as f:
        f.write(event_line + "\n")

    detail_name = f"extract_{str(total).zfill(3)}_{label}.txt"
    detail_path = os.path.join(base, detail_name)
    with open(detail_path, "w", encoding="utf-8") as f:
        f.write("Report Extraction Count\n")
        f.write("=" * 60 + "\n")
        f.write(f"session_id: {session_id}\n")
        f.write(f"timestamp_utc: {stamp}\n")
        f.write(f"report_type: {rt}\n")
        f.write(f"department: {department}\n")
        f.write(f"sub_type: {sub_type}\n")
        f.write(f"include_observation: {include_observation}\n")
        f.write(f"selected_docs: {docs}\n")
        f.write(f"event: {event_name}\n")
        f.write(f"total: {total}\n")
        f.write(f"ILA_total: {data.get('ILA', 0)}\n")
        f.write(f"FSR_total: {data.get('FSR', 0)}\n")

    log.info("[REPORT COUNT] %s | %s | %s | total=%d", session_id, rt, event_name, total)


def _gc(v: str) -> str:
    return _GARBAGE_CHARS.sub("", str(v or "")).strip()

def _fmt_inr(v: str) -> str:
    """Return plain number — no ₹ symbol. Table labels already say Rs."""
    v = _gc(v)
    if not v: return v
    # Strip OCR garbage prefix (■ appears as I before digits)
    v = re.sub(r"^[■□▪I]+(?=\d)", "", v).strip()
    # Strip any currency prefix
    c = re.sub(r"^\s*(?:₹\s*|inr\.?\s*|rs\.?\s*)", "", v, flags=re.I).strip()
    return c if any(ch.isdigit() for ch in c) else v

def _fmt_name(v: str) -> str:
    v = _gc(v)
    if not v: return ""
    if re.match(r"^(?:m/s\.?|ms\.?|mr\.?|mrs\.?|dr\.?)\s", v, re.I): return v
    first = v.split("\n")[0]
    if re.search(r"\b(?:pvt|private|limited|ltd|insurance|general|bajaj|hdfc|acme|solar|energy|power)\b", first, re.I):
        return "M/s. " + v
    return v

def _strip_md(text: str) -> str:
    if not text: return ""
    text = re.sub(r"\*{1,3}(.*?)\*{1,3}", r"\1", text, flags=re.DOTALL)
    text = _MD_UNDERSCORE_RE.sub(r"\1", text)
    text = re.sub(r"^\s*[-*#>]+\s*", "", text, flags=re.MULTILINE)
    return _gc(text).strip()

def _fix_spacing(text: str) -> str:
    if not text: return ""
    text = _space_number_units(text)
    for old, new in [("GROUNDMOUNTED","GROUND MOUNTED"),("SOLARPOWERPLANT","SOLAR POWER PLANT"),
                     ("WINDPOWERPLANT","WIND POWER PLANT"),("INDUSTRIALALLRISK","INDUSTRIAL ALL RISK")]:
        text = text.replace(old, new)
    return text

# Fields whose real value is legitimately long. `_clean` used to cut EVERY
# value at 600 characters, which silently truncated the affected-items line, a
# collected-documents list, a policy excess clause and the survey narrative --
# report data loss with no marker. The cap survives for short scalar fields,
# where it is a guard against a runaway regex match swallowing a page.
_LONG_VALUE_KEYS = {
    "affected_item_name", "affected_item_spec", "affected_items_specification",
    "item_description", "nature_extent_of_damage", "observation_and_findings",
    "our_observations", "incident_in_brief", "cause_of_loss", "preamble",
    "about_the_insured", "project_description", "page1_survey_brief",
    "policy_excess", "deductible_excess", "policy_clauses", "policy_warranties",
    "policy_conditions", "policy_exclusions", "policy_addon_covers",
    "documents_collected", "documents_requested", "reason_of_delay",
    "security_arrangement_name", "security_guards", "cctv_detail",
    "insureds_claim", "co_insurance_rows", "sum_insured", "si_ai_rows",
    "held_in_presence_of", "place_held_at", "location_of_loss", "risk_location",
    "insured", "insurer", "insured_address", "insurer_address",
}
_SHORT_VALUE_CAP = 600


def _clean(v: str, key: str = "") -> str:
    """The write choke point for every report field the prefetch produces.

    This is where the CANONICAL rules belong — the report data itself must be
    English, carry canonical money and carry canonical list markers, so that
    the Report Builder, the PDF and the DOCX all see the same text. The
    renderers' _gc() applies the same (idempotent) rules as a backstop for
    values cached before these rules existed.
    """
    v = _strip_md(str(v or "").strip())
    v = _fix_spacing(v)
    if _GARBAGE_TEXT.search(v[:200]): return ""
    v = canonical_report_text(v)
    if key in _AMOUNT_KEYS: v = _fmt_inr(v)
    elif key in _NAME_KEYS: v = _fmt_name(v)
    # FIX: project capacity — append MW if just a number
    if key == "solar_project_capacity" and re.match(r"^\d+$", v.strip()):
        v = v.strip() + " MW"
    # FIX: policy period — fix "Mid-\nnight" or "Mid-night" → "Midnight"
    if key == "policy_period":
        v = re.sub(r"Mid-\s*\n?\s*night", "Midnight", v, flags=re.I)
        v = re.sub(r"\s+", " ", v).strip()
    return v if key in _LONG_VALUE_KEYS else v[:_SHORT_VALUE_CAP]

def _is_garbage(v: str) -> bool:
    return not v or len(v.strip()) < 2 or bool(_GARBAGE_TEXT.search(v[:300]))


def _is_blankish(v: Any) -> bool:
    s = str(v or "").strip().lower()
    return (not s) or s in {"n/a", "na", "none", "null", "awaited", "-"}


def total_si_from_text(full_text: str) -> str:
    """The total Sum Insured a policy text prints UNDER A SUM-INSURED LABEL
    ('Total SI', 'Total S.I.', 'Total Sum Insured'), or ''. A bare 'Total' is a
    premium / tax / receipt total (a schedule's premium 'Total' line was once
    printed as the Total Sum Insured): it is never read here."""
    lbl = r"Total\s*(?:Sum\s*Insured|S\.?\s*I\b\.?)"
    for rx in (lbl + r"[^\n]{0,200}(?:\n|:)\s*[-–:]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]{5,}(?:\.\d{1,2})?)",
               lbl + r"\s*[:\-]?\s*[-–:]?\s*(?:Rs\.?|INR|₹)?\s*([\d,]{5,}(?:\.\d{1,2})?)",
               lbl + r"[^\d\n]{0,140}([\d,]{5,}(?:\.\d{1,2})?)"):
        m = re.search(rx, full_text or "", re.I)
        if m:
            v = m.group(1).strip().strip(",")
            if v and len(v.replace(",", "")) >= 6:
                return v
    return ""


# ─── API-AUTHORITATIVE FIELDS ────────────────────────────────────────────────
# Structured values the website API owns outright. Document extraction may FILL
# them when the API is blank, never REWRITE them. Enforced once at the end of
# precompute_report_assets rather than at each writer: ~2,000 lines of regex and
# several post-LLM "cleanup" passes mutate `fields` after the API load, and one
# of them (_normalize_appointed_by, called on any value containing "@") re-derived
# Appointed By from the intimation mail's From: block and clobbered the API value
# while `prov` still claimed source=website_api.
#
# insured / insurer are deliberately NOT here: they are enriched with the
# document address block on purpose (see _best_insured_address).
_API_AUTHORITATIVE = {
    "appointed_by", "held_in_presence_of", "date_of_appointment", "date_of_survey",
    "date_of_intimation",
    "date_of_loss", "location_of_loss", "policy_no", "policy_period",
    "insurer_claim_no", "insured_claim_no", "ref_no", "md_intimated_loss",
}


def _prime_policy_v2(repo: Dict[str, Any], session_id: str,
                     all_pages: List[Tuple[str, int, str]], router=None) -> None:
    """POLICY_ENGINE=v2 only: this run's inputs for the policy engine, placed on the
    repo (run-local, `_v2_*`, never persisted) — the policy documents' page text and
    the CLAIM documents' page text (the OCR engine's own cache, never a new OCR), the
    website API claim record, and the injected P9 mapping call (the classify tier).
    Only the P9 mapping cache is ever re-saved (`_save_policy_mapping`)."""
    from backend.policy_engine.adapter import claim_documents, stored_pages
    from backend.rag.ingestion import session_upload_dir
    folder = session_upload_dir(session_id)
    # ONE split (the adapter's, the same one its claim model reads): a policy-class
    # document P8's S0 did not read as a contract is claim evidence, never both
    claim_names = sorted(claim_documents(repo))
    names = [n for n in (repo.get("doc_types") or {}) if n not in claim_names]
    fallback: Dict[str, List[dict]] = {}
    for fn, pno, text in all_pages or []:
        fallback.setdefault(fn, []).append({"page_no": pno, "text": text or "", "method": ""})
    repo["_v2_pages"] = stored_pages(folder, names, fallback)
    # P9: claim facts are grounded against the CLAIM documents' own stored text only
    repo["_v2_claim_pages"] = stored_pages(folder, claim_names, fallback)
    if router is not None:
        repo["_v2_mapping_call"] = _mapping_call(router, session_id)
    api: Dict[str, Any] = {}
    try:
        with open(os.path.join(folder, "_api_fields.json"), encoding="utf-8") as fh:
            api = (json.load(fh) or {}).get("raw_summary") or {}
    except Exception:
        api = {}
    repo["_v2_api_record"] = api


def _mapping_call(router, session_id: str):
    """POLICY_ENGINE=v2 (P9): the ONE claim-to-policy mapping call, injected into the
    engine's mapping stage — the classify tier, its own ledger operation, the event's
    claim facts as the cached prefix (rule 1 of the mapping prompt reads them), the
    completion contract carried back as (text, complete). A86: the reply's transport shape is requested
    through the provider's native structured output; the engine still parses it strictly."""
    def call(prompt: str, prefix: str, max_tokens: int):
        from backend.llm.router import call_with_completion, case_scope
        from backend.policy_engine.adapter import p9_reply_schema
        with case_scope(session_id, "policy_mapping"):
            oc = call_with_completion(router, "cached_complete", prompt, cache_context=prefix,
                                      task="classify", max_tokens=max_tokens,
                                      output_schema=p9_reply_schema(prompt))
        return oc.text, oc.complete
    return call


def _save_policy_mapping(repo: Dict[str, Any], session_id: str) -> None:
    """POLICY_ENGINE=v2 (P9): persist a NEW mapping result (the cache the next run
    reuses for identical inputs) — the repo as built, without this run's `_v2_*`
    inputs; nothing else of the repo changes here."""
    if not repo.pop("_v2_mapping_dirty", False):
        return
    from backend.rag.doc_repo import _save_repo
    _save_repo(session_id, {k: v for k, v in repo.items()
                            if not k.startswith("_v2_") and k != "_page_kinds"})


def _api_locks(key: str, v: Any) -> bool:
    """Whether an API value locks `key`. Blankish never does; under POLICY_ENGINE=v2 a
    PLACEHOLDER ('Other', 'NA', 'Unknown' ...) of a policy-core key does not either
    (plan 17 Q7: it ranks below the policy document). v1 is unchanged."""
    if _is_blankish(v):
        return False
    if key in _POLICY_CORE_KEYS:
        from backend.policy_engine import engine_version as _pe_version
        if _pe_version() == "v2":
            from backend.policy_engine.adapter import is_api_placeholder
            return not is_api_placeholder(v)
    return True


_POLICY_CORE_KEYS = {"policy_no", "policy_period", "insured", "insurer"}


def _restore_api_authoritative(fields: Dict[str, str], prov: Dict[str, Any],
                               api_fields: Dict[str, str], *, fire_ila: bool = False) -> None:
    """Re-assert every non-blank API-authoritative value. Mutates in place.

    "Non-blank" is _is_blankish, so an API value of "Awaited"/""/null does NOT
    lock the field — document extraction is free to fill it.
    """
    keys = _API_AUTHORITATIVE | ({"insured", "insurer", "type_of_policy", "cause_of_loss_short",
                                  "cause_of_loss_brief"} if fire_ila else set())
    for k in keys:
        v = (api_fields or {}).get(k)
        if not (not _is_blankish(v) if fire_ila else _api_locks(k, v)):
            continue
        v = str(v).strip()
        if str(fields.get(k, "")).strip() != v:
            log.info("API precedence: restoring %s from website API", k)
            fields[k] = v
        prov[k] = {"source": "website_api"}


def _canonical_parties(fields: Dict[str, str], prov: Dict[str, Any],
                       api_fields: Dict[str, str],
                       repo: Optional[Dict[str, Any]] = None) -> None:
    """insured / insurer, the last word. Mutates in place.

    The website API's legal NAME always wins; its own address when it gives
    one, else the address the documents supplied. The name ends at its legal
    form ("X LTD-Unit-II" -> name "X LTD", "Unit-II" joins the address).
    Several writers above (regex rebuilds, the AI key-field pass, the repo
    filler) replace these values, so the rule is asserted once, here. The
    split halves are written too, so no consumer re-derives them."""
    from backend.rag.report_text import (canonical_party, merge_party, split_party,
                                         extend_person_name)
    for k in ("insured", "insurer"):
        api, cur = (api_fields or {}).get(k), fields.get(k, "")
        if not _api_locks(k, api):
            v = canonical_party(cur)
        else:
            v = merge_party(api, cur)
            prov[k] = dict(prov.get(k) or {}, source="website_api")
            # A PERSON's name the API shortened ("A B" where every document
            # says "A B C") is completed from the documents -- only when
            # several documents agree; never an entity's legal name.
            if k == "insured" and repo:
                from backend.rag.doc_repo import repo_get_all
                _nm, _ad = split_party(v)
                _docs = [str(c.get("value") or "").split("\n")[0]
                         for c in repo_get_all(repo, "insured")]
                _docs += [str(vv) for c in repo_get_all(repo, "key_values")
                          if isinstance(c.get("value"), dict)
                          for kk, vv in c["value"].items()
                          if re.search(r"insured|account\s*holder", str(kk), re.I)]
                _full, _srcs = extend_person_name(_nm, _docs)
                if _full != _nm:
                    v = _full + ("\n" + _ad if _ad else "")
                    prov[k] = dict(prov[k], name_completed_from_documents=_srcs,
                                   api_name=_nm)
        if not v:
            continue
        fields[k] = _fmt_name(v)
        name, addr = split_party(fields[k])
        fields[k + "_name"] = re.sub(r"^\s*M\s*/\s*s\.?\s+", "", name, flags=re.I)
        fields[k + "_address"] = addr
        prov[k + "_name"] = prov[k + "_address"] = {"source": "derived:" + k}


class JSONParseResult(NamedTuple):
    data: Dict[str, Any]
    complete: bool


def _robust_json_parse(s: str, expected_keys: Optional[List[str]] = None) -> JSONParseResult:
    """Parse JSON from LLM output with multiple fallback strategies.
    
    Handles common LLM JSON failures:
    - Literal newlines inside string values
    - Trailing commas
    - Unescaped quotes
    - Code fence wrappers
    - Partial / truncated output
    
    Returns ``(data, complete)``. Any repair or field salvage is diagnostic
    only and therefore returns ``complete=False``.
    """
    if not s or not s.strip():
        return JSONParseResult({}, False)
    
    s = s.strip()
    # Strip code fences if present
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"```\s*$", "", s).strip()
    # Extract JSON object
    m = re.search(r"\{.*\}", s, re.DOTALL)
    if m:
        s = m.group(0)
    
    # Strategy 1: direct parse
    try:
        data = json.loads(s)
        return JSONParseResult(data if isinstance(data, dict) else {}, isinstance(data, dict))
    except json.JSONDecodeError:
        pass
    
    # Strategy 2: fix newlines inside string values
    try:
        fixed = re.sub(
            r'(?<=": ")(.*?)(?="\s*[,\}])',
            lambda m: m.group(0).replace('\n', '\\n').replace('\r', ''),
            s, flags=re.DOTALL
        )
        data = json.loads(fixed)
        return JSONParseResult(data if isinstance(data, dict) else {}, False)
    except json.JSONDecodeError:
        pass
    
    # Strategy 3: aggressive newline replacement
    try:
        fixed2 = s.replace('\n', '\\n').replace('\r', '')
        fixed2 = re.sub(r'\\n\s*"', '\n"', fixed2)
        fixed2 = re.sub(r'\\n\s*\}', '\n}', fixed2)
        data = json.loads(fixed2)
        return JSONParseResult(data if isinstance(data, dict) else {}, False)
    except json.JSONDecodeError:
        pass
    
    # Strategy 4: regex extract each known key individually.
    # This is the safety net — it recovers fields from an answer that is
    # malformed or was CUT OFF by the completion budget. What it returns is
    # therefore PARTIAL by definition, so it says so: a caller reading this
    # without the warning would take an answer that stopped early for a
    # complete one (P0-A).
    log.warning("LLM answer was not valid JSON — recovering individual fields; "
                "the result is PARTIAL and any key the model never reached is "
                "absent, not empty")
    result = {}
    # Use expected_keys or fall back to common rich-content keys
    keys_to_try = expected_keys or [
        "regarding", "preamble", "about_the_insured",
        "affected_item_name", "item_description",
        "nature_extent_of_damage", "observation_and_findings",
        "incident_in_brief", "our_observations", "cause_of_loss",
    ]
    for key in keys_to_try:
        # Match: "key": "value with possibly escaped quotes"
        # Allow value to contain escaped quotes \"  and stop at unescaped quote followed by comma/brace
        pattern = rf'"{re.escape(key)}"\s*:\s*"((?:[^"\\]|\\.)*)"\s*[,\}}]'
        km = re.search(pattern, s, re.DOTALL)
        if km:
            val = km.group(1)
            # Unescape common escape sequences
            val = val.replace('\\n', '\n').replace('\\"', '"').replace('\\t', '\t').replace('\\\\', '\\')
            result[key] = val
    
    return JSONParseResult(result, False)


def _looks_like_excess_clause(v: str) -> bool:
    txt = _gc(v).strip()
    if not txt:
        return False
    tl = txt.lower()
    bad_terms = [
        "infectious diseases", "infectious disease", "corona", "covid",
        "communicable disease", "forfeiture", "cyber risk exclusion",
        "sanction and limitations", "exclusion for direct",
    ]
    if any(b in tl for b in bad_terms):
        return False
    has_pct = "%" in txt
    has_claim = bool(re.search(r"\bclaim\b", txt, re.I))
    has_min = bool(re.search(r"minimum|minim(?:um)?|subject\s*to", txt, re.I))
    has_amt = bool(re.search(r"(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}", txt, re.I))
    return has_pct and has_claim and has_min and has_amt


def _extract_excess_clause(full_text: str) -> str:
    if not full_text:
        return ""

    patterns = [
        r"(?:Excess|Deductibles?)\s*[-:\s]*(\d{1,3}\s*%[^\n]{0,180}?"
        r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}(?:\/-)?[^\n]{0,40})",
        r"(?:Material\s*Damage\s*section\s*[-:]\s*)(\d{1,3}\s*%[^\n]{0,180}?"
        r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}(?:\/-)?[^\n]{0,40})",
        r"(\d{1,3}\s*%\s*of\s*the?\s*claim\s*amount[^\n]{0,180}?"
        r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}(?:\/-)?[^\n]{0,40})",
    ]

    for pat in patterns:
        m = re.search(pat, full_text, re.I | re.DOTALL)
        if not m:
            continue
        cand = m.group(1) if m.lastindex else m.group(0)
        cand = re.sub(r"minim\s*-\s*um", "minimum", cand, flags=re.I)
        # Stop at next numbered clause ("2. Warranted...", "3. Other...")
        cand = re.sub(r"\s+\d+\.\s+(?:Warranted|Other|Provided|Subject|As\s*per).*", "", cand, flags=re.I | re.DOTALL)
        # Strip trailing orphan number like "...claim. 2."
        cand = re.sub(r"\s*\d+\.?\s*$", "", cand).strip(" ,")
        cand = re.sub(r"\s+", " ", cand).strip(" ,")
        if _looks_like_excess_clause(cand):
            return cand
    return ""


def _normalize_appointed_by(raw_value: str, full_text: str = "") -> str:
    """
    Normalize appointed_by into strict two-line format:
      1) Name (Designation if available)
      2) Email: <id>
    Removes email/domain fragments from the name line.
    """
    src = (raw_value or "").strip()
    source_for_from = full_text if full_text else src

    from_m = re.search(
        r"From\s*:\s*([^\n<]+?)(?:\s*<\s*([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\s*>)",
        source_for_from,
        re.I,
    )

    email = ""
    if from_m:
        left = from_m.group(1).strip()
        email = (from_m.group(2) or "").strip()
    else:
        left = src
        em = re.search(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})", src)
        email = em.group(1).strip() if em else ""

    # A From: line is a line. Anything longer is mail body that leaked in
    # (this is how "Ch36 Nonmotor (03598 Intimation of claim Dear Sir, ...)"
    # became an Appointed By value), so cut it before mining it for a name.
    if len(left) > 120:
        left = left[:120]
    parts = [p.strip() for p in re.split(r"/|\\\\|\|", left) if p.strip()]
    name_raw = parts[0] if parts else left
    name_raw = re.sub(r"^From\s*:\s*", "", name_raw, flags=re.I).strip()
    # Guard against empty splitlines() output (can happen after aggressive cleanup).
    _name_lines = [ln.strip() for ln in name_raw.splitlines() if ln.strip()]
    name_raw = _name_lines[0] if _name_lines else name_raw
    name_raw = re.sub(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", "", name_raw)

    # Remove domain-like pieces even without '@' (e.g., 'Sachin.Bansal BajajGeneral.com')
    tokens = []
    for tk in re.split(r"\s+", name_raw):
        if not tk:
            continue
        if re.search(r"@|\.com$|\.in$|\.org$|\.net$|\.co$", tk, re.I):
            continue
        # Drop long dot-joined fragments typical of email IDs (keep short initials like T.K)
        if "." in tk and len(tk) > 4:
            continue
        if re.match(r"email[:;]?$", tk, re.I):
            continue
        tokens.append(tk)
    name_clean = re.sub(r"[^A-Za-z\s\.]", " ", " ".join(tokens))
    name_clean = re.sub(r"\b(?:Mr|Ms|Mrs|Dr)\.?\b", "", name_clean, flags=re.I)
    name_clean = re.sub(r"\s+", " ", name_clean).strip(" .")

    desig = ""
    if len(parts) > 1:
        desig_candidates = []
        for p in parts[1:]:
            if len(p) > 60:
                continue  # a designation is a job title, not a sentence
            if re.search(r"claim|manager|surveyor|officer|head|underwrit|non\s*motor|motor", p, re.I):
                desig_candidates.append(re.sub(r"\s+", " ", p).strip())
        if desig_candidates:
            desig = " / ".join(desig_candidates[:2])

    # If no name from slash format, try email local-part as fallback person hint
    if not name_clean and email:
        local = email.split("@")[0]
        local = re.sub(r"[._\-]+", " ", local)
        name_clean = re.sub(r"\s+", " ", local).strip().title()

    # If email is present and name contains email-like artifacts, prefer email local-part.
    if email and ("." in name_clean or len(name_clean.split()) > 4):
        local = email.split("@")[0]
        local = re.sub(r"[._\-]+", " ", local)
        local_name = re.sub(r"\s+", " ", local).strip().title()
        if len(local_name.split()) >= 2:
            name_clean = local_name

    if not name_clean or len(name_clean) < 3:
        return ""

    line1 = f"Mr. {name_clean}" if not re.match(r"^(Mr|Ms|Mrs|Dr)\.?\s", name_clean, re.I) else name_clean
    if desig:
        line1 = f"{line1} ({desig})"
    if email:
        return f"{line1}\nEmail: {email}"
    return line1


# Label variants for the two survey fields that differ most between the JIR
# grid and the Minutes-of-Meeting header. Defined once so the extractor and the
# stop-label list can never drift apart.
_HELD_PRESENCE_LBL = (r"Held\s*In\s*Presence\s*of|Insured\s*Re.?present\w*\s*Details?"
                      r"|Insured\s*Re.?present\w*['’]?s?\s*Name[^:\n]*"
                      r"|Persons?\s*Present")
_PLACE_HELD_LBL = (r"Place\s*Held\s*At|Place\s*of\s*Survey"
                   r"|Location\s*Held|Place\s*Held")


def _extract_survey_value(text: str, label_pattern: str, stop_labels: List[str]) -> str:
    """Extract a labeled survey value up to the next known label."""
    if not text:
        return ""
    stop = "|".join(stop_labels)
    # JIR tables number their rows, so a flattened line reads "6: Date of
    # Survey: 31/07/2026" — the label is not at column 0. Allow an optional
    # leading serial on both the label anchor and the stop-label lookahead.
    _sn = r"(?:\d{1,3}\s*[:.\)\-]\s*)?"
    # A flattened table row can hold TWO label/value pairs ("... : Location Held
    # <value>"), so a cell boundary (":") is a valid label anchor as well.
    _anchor = rf"(?:^|\n|:)\s*{_sn}"
    m = re.search(
        rf"{_anchor}(?:{label_pattern})\s*[:\-]?\s*(.+?)(?=(?:\n|:)\s*{_sn}(?:{stop})\b|$)",
        text,
        re.I | re.S,
    )
    if not m:
        return ""
    val = re.sub(r"\s+", " ", m.group(1)).strip(" -:\n\t")
    return val


def _parse_survey_fields(text: str) -> Dict[str, str]:
    """Parse survey particulars from JIR/MOM text in a label-aware way.

    JIR documents have a tall table of labelled rows. To avoid one field bleeding
    into the next, the stop_labels list must cover EVERY label that can appear
    after the field we're extracting. Missing labels here is the #1 cause of
    runaway extraction (e.g. Held In Presence absorbing the entire JIR table).
    """
    text = _flatten_markup(text)   # cloud OCR returns HTML/markdown tables
    out: Dict[str, str] = {}
    stop_labels = [
        # Survey-block labels
        r"Date\s*of\s*Survey", r"Survey\s*Date",
        _HELD_PRESENCE_LBL, _PLACE_HELD_LBL,
        r"Designation", r"Documents?\s*Collected", r"Time\s*Held",
        r"Is\s*It\s*Different\s*Than\s*Intended",
        r"Reason\s*of\s*Delay",
        r"Survey\s*Particulars",
        # Loss-block labels
        r"Occurrence\s*of\s*Loss", r"Statement\s*of",
        r"Estimate\s*of\s*Material", r"Estimate\s*of\s*BI",
        r"Cause\s*of\s*[Ll]oss", r"Date\s*of\s*Loss",
        r"Location\s*of\s*Loss",
        r"Daily\s*Generation",
        # JIR project-info block labels (these were missing — bug F3)
        r"Solar\s*Plant\s*Name", r"Total\s*Project\s*Capacity",
        r"Area\s*of\s*Project", r"Date\s*of\s*Starting",
        r"O&M;?\s*Contractor", r"Security\s*Details",
        r"Electricity\s*Sale", r"No\.?\s*of\s*solar\s*Panels?",
        r"Rating\s*of\s*individual", r"Sr\.?\s*no\s*of\s*Modules",
        r"Solar\s*Panel\s*Supplier", r"Transformer\s*Details",
        r"Invertors?\s*Details", r"No\.?\s*of\s*Modules",
        r"No\.?\s*of\s*Strings?",
        r"No\.?\s*of\s*Inverters",
        # AKG header / signature labels
        r"AKG\s*Ref", r"Insured\s*Claim",
        r"Sign\s*[/]?\s*Stamp",
    ]

    d = _extract_survey_value(text, r"Date\s*of\s*Survey|Survey\s*Date", stop_labels)
    if d:
        dm = re.search(r"(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}|\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4})", d)
        out["date_of_survey"] = dm.group(1).strip() if dm else d

    h = _extract_survey_value(text, _HELD_PRESENCE_LBL, stop_labels)
    if h:
        # Keep only the first line (person name + optional contact)
        # Drop any leftover label-like content that snuck through
        first_line = h.split("\n")[0].strip()
        # If line contains only a name + phone, keep it. If it contains 50+ chars
        # of mixed content, try to extract just the "Mr/Ms <Name> - <Phone>" pattern.
        if len(first_line) > 80 or " " not in first_line[:60]:
            nm = re.search(
                r"((?:Mr|Ms|Mrs|Dr)\.?\s+[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,3}"
                r"(?:\s*[-,]?\s*\d{10})?)",
                first_line)
            if nm:
                first_line = nm.group(1).strip()
        out["held_in_presence_of"] = first_line

    p = _extract_survey_value(text, _PLACE_HELD_LBL, stop_labels)
    if p and not re.search(r"occurrence\s*of\s*loss|statement\s*of|eyewitness|estimate\s*of\s*material", p, re.I):
        out["place_held_at"] = p

    diff = _extract_survey_value(text, r"Is\s*It\s*Different\s*Than\s*Intended", stop_labels)
    if diff:
        yn = re.search(r"\b(yes|no|n/?a)\b", diff, re.I)
        if yn:
            v = yn.group(1).upper().replace("/", "")
            out["is_different_than_intended"] = "Yes" if v == "YES" else ("No" if v == "NO" else "N/A")
        else:
            out["is_different_than_intended"] = diff

    rd = _extract_survey_value(text, r"Reason\s*of\s*Delay(?:\s*in\s*Holding\s*the\s*Survey)?", stop_labels)
    if rd:
        out["reason_of_delay"] = rd

    return out


def _build_doc_repo(session_id: str, selected_docs=None) -> Dict[str, Dict]:
    """
    Build a per-document repository for this session.
    
    Returns dict keyed by doc_type:
    {
      "POLICY":      {"pages": [(fn,pg,text),...], "full_text": "...", "filenames": [...]},
      "JIR":         {"pages": [...], "full_text": "...", "filenames": [...]},
      "INTIMATION":  {...},
      "REPAIR_EST":  {...},
      "POLICE":      {...},
      "STATEMENT":   {...},
      "OTHER":       {...},
    }
    
    Uses filename heuristics + content signals to classify.
    Each document is processed INDEPENDENTLY — no cross-doc confusion.
    """
    import glob as _glob
    from backend.rag.ingestion import session_upload_dir
    session_dir = session_upload_dir(session_id)
    
    repo: Dict[str, Dict] = {
        "POLICY":     {"pages": [], "full_text": "", "filenames": []},
        "JIR":        {"pages": [], "full_text": "", "filenames": []},
        "INTIMATION": {"pages": [], "full_text": "", "filenames": []},
        "REPAIR_EST": {"pages": [], "full_text": "", "filenames": []},
        "POLICE":     {"pages": [], "full_text": "", "filenames": []},
        "STATEMENT":  {"pages": [], "full_text": "", "filenames": []},
        "OTHER":      {"pages": [], "full_text": "", "filenames": []},
    }
    
    if not os.path.isdir(session_dir):
        return repo
    
    sel = {os.path.basename(d).strip().lower() for d in (selected_docs or [])}
    
    def _classify_doc(filename: str, text_sample: str) -> str:
        fn = filename.lower()
        text_l = text_sample[:3000].lower()
        
        # Filename-based classification (high confidence)
        if any(k in fn for k in ("policy", "schedule", "proposal")): return "POLICY"
        if any(k in fn for k in ("jir", "joint", "inspection", "mom", "minutes", "survey_report")): return "JIR"
        if any(k in fn for k in ("intim", "mail", "email", "appoint")): return "INTIMATION"
        if any(k in fn for k in ("repair", "estimate", "quote", "restoration")): return "REPAIR_EST"
        if any(k in fn for k in ("police", "fir", "complaint", "ncr")): return "POLICE"
        if any(k in fn for k in ("statement", "eyewitness", "witness", "affidavit")): return "STATEMENT"
        
        # Content-based classification
        if re.search(r"policy\s*(?:no|number|schedule)|period\s*of\s*insurance|sum\s*insured.*rs|premium.*rs", text_l): return "POLICY"
        if re.search(r"joint\s*inspection|date\s*of\s*survey|survey\s*particulars|held\s*in\s*presence", text_l): return "JIR"
        if re.search(r"from\s*:.*@|subject\s*:|claim\s*intimation|dear\s*(?:sir|madam)", text_l): return "INTIMATION"
        if re.search(r"repair\s*estimate|restoration\s*cost|grand\s*total|labour\s*charges", text_l): return "REPAIR_EST"
        if re.search(r"first\s*information|police\s*station|fir\s*no|section\s*379|ipc", text_l): return "POLICE"
        if re.search(r"statement.*eyewitness|i\s*am.*working|hereby\s*state", text_l): return "STATEMENT"
        
        return "OTHER"
    
    # Load pages using OCR cache or PyMuPDF
    try:
        from backend.ocr.engine import _load_cache as _oc
        for path in _glob.glob(os.path.join(session_dir, "*.pdf")):
            fn = os.path.basename(path)
            if sel and fn.lower() not in sel:
                continue
            doc_pages = []
            cache = _oc(path) or {}
            for pg in cache.get("pages", []):
                t = str(pg.get("text") or "").strip()
                if t:
                    doc_pages.append((fn, int(pg.get("page") or 0), t))
            
            if not doc_pages:
                # PyMuPDF fallback
                try:
                    import fitz
                    doc = fitz.open(path)
                    for i, page in enumerate(doc):
                        t = (page.get_text("text") or "").strip()
                        if t:
                            doc_pages.append((fn, i+1, t))
                    doc.close()
                except Exception:
                    pass
            
            if not doc_pages:
                continue
            
            # Classify this document
            sample_text = " ".join(t for _, _, t in doc_pages[:3])
            doc_type = _classify_doc(fn, sample_text)
            
            repo[doc_type]["pages"].extend(doc_pages)
            repo[doc_type]["filenames"].append(fn)
            log.info("Doc repo: %s → %s (%d pages)", fn, doc_type, len(doc_pages))
    
    except Exception as e:
        log.warning("_build_doc_repo failed: %s", e)
    
    # Build full_text for each doc type
    for dtype in repo:
        if repo[dtype]["pages"]:
            repo[dtype]["full_text"] = "\n\n".join(t for _, _, t in repo[dtype]["pages"])
    
    return repo


# Documents whose pages were NOT all read (OCR_MAX_PDF_PAGES). Silent loss of
# pages is exactly the failure this system may not have, so the fact is carried
# out of _get_all_pages and shown to the surveyor in the reconciliation panel.
# Keyed by session so a concurrent second case cannot read the first's notes.
_COVERAGE_NOTES: Dict[str, List[str]] = {}


# Loading every document's pages means reading (and JSON-parsing) the whole OCR
# cache for the case — megabytes, and identical every time within one run. It is
# called at least twice per prefetch and again from the context builder, so the
# result is memoised on the FILES THEMSELVES: the key carries each path's size
# and mtime, so a re-uploaded or re-OCR'd document invalidates it immediately.
_PAGES_MEMO: Dict[Any, List[Tuple[str, int, str]]] = {}
_PAGES_COV_MEMO: Dict[Any, List[str]] = {}
# How each page was READ -- 'digital' (the document's own text layer on a page
# that is not a raster scan) or 'ocr' -- per case: {file: {page: kind}}. The
# reconciliation uses it to tell a document's exact text from an OCR reading
# (repo_fill.spec_conflicts). Same key and lifetime as the page memo.
_PAGE_KINDS: Dict[str, Dict[str, Dict[str, str]]] = {}
_PAGES_KIND_MEMO: Dict[Any, Dict[str, Dict[str, str]]] = {}
# The evidence inventory ({file: content hash}) of the case's last page read -- what a
# derived state records it was built from (payload["evidence_inventory"]).
_INVENTORY: Dict[str, Dict[str, str]] = {}
_pages_memo_lock = threading.Lock()


def _source_read_incomplete(notes) -> bool:
    return any(str(note).split(":", 1)[0] in {
        "OCR_PAGE_MISSING", "OCR_TIMEOUT", "OCR_PAGE_FAILED", "OCR_EMPTY_RESPONSE",
        "SOURCE_UNREADABLE", "PAGES_NOT_READ", "OCR_PAGE_ALIGNMENT_UNCERTAIN"} for note in notes or [])


def _get_all_pages(session_id: str, selected_docs: Optional[List[str]] = None) -> List[Tuple[str,int,str]]:
    import glob as _glob
    pages: List[Tuple[str,int,str]] = []
    _cov: List[str] = []
    kinds: Dict[str, Dict[str, str]] = {}
    # P0-5: session_id arrives from a path parameter
    # (/api/report/prefetch/{session_id}). Joined raw it is a directory
    # traversal. session_upload_dir() is the one resolver (sanitize + project
    # root); the sanitized id is also this function's memo / coverage-note key.
    from backend.rag.ingestion import sanitize_id as _sid, session_upload_dir
    session_id = _sid(session_id)
    session_dir = session_upload_dir(session_id)
    _INVENTORY.pop(session_id, None)          # never a previous read's inventory
    if not os.path.isdir(session_dir): return pages
    sel = {os.path.basename(d).strip().lower() for d in (selected_docs or [])}
    # Real OCR text, always. extract_pdf_text serves the OCR cache when warm
    # (instant) and runs the full pipeline (Sarvam for scanned pages) on a
    # miss. The old code read the cache dict directly and, on any miss, fell
    # back to raw fitz get_text() — i.e. the scanner app's embedded garbage
    # OCR layer — which is how wrong dates/refs reached the report.
    #
    # P1-4/P7: the glob used to be "*.pdf" only, so DOCX, TXT and photographed
    # evidence (jpg/png/tif) were accepted at upload and indexed for chat but
    # NEVER reached report extraction. On Windows the glob also matches ".PDF",
    # so paths are de-duplicated on realpath (NOT normcase — lowercasing the
    # path makes the pipeline treat it as a second, new document).
    _seen: set = set()
    _paths = []
    for _pat in ("*.pdf", "*.docx", "*.xlsx", "*.csv", "*.txt", "*.png", "*.jpg", "*.jpeg",
                 "*.webp", "*.bmp", "*.tif", "*.tiff"):
        for _p in _glob.glob(os.path.join(session_dir, _pat)):
            _rp = os.path.realpath(_p)
            if _rp in _seen:
                continue
            _seen.add(_rp)
            _paths.append(_p)

    # ONLY active evidence: a document whose ingestion is still running (or was
    # interrupted) or failed is never read for a report -- and never re-OCR'd here at
    # the report's cost; it is named to the surveyor instead (re-upload to include it).
    from backend.rag.ingestion import inactive_documents, file_sha256
    _inactive = {d["name"]: d for d in inactive_documents(session_id)}
    for _p in [p for p in _paths if os.path.basename(p) in _inactive]:
        _d = _inactive[os.path.basename(_p)]
        _cov.append("DOCUMENT_NOT_PROCESSED: %s - %s; it is not used in this report until it is "
                    "uploaded again" % (_d["name"], "its upload is still being processed or was interrupted"
                                        if _d["status"] == "pending" else
                                        "its text could not be read at upload (%s)"
                                        % (_d.get("error") or "unreadable").replace(";", ",")))
        _paths.remove(_p)

    _sig = (session_id, tuple(sorted(sel)),
            tuple(sorted((os.path.basename(_p), file_sha256(_p)) for _p in _paths)))
    # the evidence inventory THIS read is built from ({name: content hash})
    _inv = {os.path.basename(_p): file_sha256(_p) for _p in _paths
            if not sel or os.path.basename(_p).lower() in sel}
    with _pages_memo_lock:
        _hit = _PAGES_MEMO.get(_sig)
        if _hit is not None and not _source_read_incomplete(_PAGES_COV_MEMO.get(_sig)):
            _cached_cov = _PAGES_COV_MEMO.get(_sig) or []
            _PAGE_KINDS[session_id] = _PAGES_KIND_MEMO.get(_sig) or {}
            _INVENTORY[session_id] = dict(_inv)
            if _cached_cov:
                _COVERAGE_NOTES[session_id] = list(_cached_cov)
            return list(_hit)

    for p in sorted(_paths):
        fn = os.path.basename(p)
        if fn == ".ingestion_meta.json": continue
        if sel and fn.lower() not in sel: continue
        _ext = os.path.splitext(fn)[1].lower()
        if _ext == ".pdf":
            try:
                from backend.ocr.engine import extract_pdf_text, page_failures
                res = extract_pdf_text(p) or {}
                for failure in page_failures(res):
                    _cov.append("%s: %s page %s - transcription unavailable (%s); source review required" % (
                        failure["code"], fn, failure["page"] or "unknown", failure["method"]))
                _tp = int(res.get("truncated_pages") or 0)
                if _tp > 0:
                    _cov.append(
                        "PAGES_NOT_READ: %s - only the first %s of %s page(s) "
                        "were read (OCR_MAX_PDF_PAGES). Anything on the "
                        "remaining %s page(s) is NOT in this report."
                        % (fn, res.get("page_count") or "?",
                           res.get("page_count_total") or "?", _tp))
                try:
                    from backend.ocr.engine import _scanned_page_set
                    _scans = _scanned_page_set(p)
                except Exception:
                    _scans = None          # unknown -> nothing counts as digital
                _unal = [str(pg.get("page")) for pg in res.get("pages", [])
                         if pg.get("method") == "sarvam_unaligned"]
                if _unal:
                    _cov.append(
                        "OCR_PAGE_ALIGNMENT_UNCERTAIN: %s - the OCR text of page(s) %s "
                        "could not be placed on its source page with certainty; "
                        "page citations there may be off. Nothing was dropped."
                        % (fn, ", ".join(_unal)))
                for pg in res.get("pages", []):
                    t = str(pg.get("text") or "").strip()
                    _pn = int(pg.get("page") or 0)
                    if t: pages.append((fn, _pn, t))
                    # digital = the engine took the page's own text layer on a
                    # page that is not a raster scan (engine._process_page).
                    kinds.setdefault(fn, {})[str(_pn)] = (
                        "digital" if _scans is not None and (_pn - 1) not in _scans
                        and (str(pg.get("method") or "").startswith("plumber(")
                             or pg.get("method") == "native_pdf")
                        else "ocr")
            except SR.StrictProviderAttemptFailed:
                raise
            except Exception as e:
                log.warning("SOURCE_UNREADABLE: OCR read failed for %s (%s)", fn, type(e).__name__)
                _cov.append("SOURCE_UNREADABLE: %s - source transcription unavailable; no raw-text fallback accepted" % fn)
        else:
            # DOCX / TXT / images: reuse the ingestion extractor, which already
            # handles every allowed extension (python-docx, plain read,
            # engine.extract_image_text). No second implementation.
            try:
                from backend.rag.ingestion import _extract_text_from_file
                _kind = "digital" if _ext in (".docx", ".xlsx", ".csv", ".txt") else "ocr"
                for _i, _d in enumerate(_extract_text_from_file(p) or [], 1):
                    for _flag in (_d.metadata or {}).get('source_quality_flags') or []:
                        _cov.append('%s: %s - source values require confirmation' % (_flag, fn))
                    t = str(getattr(_d, "text", "") or "").strip()
                    if t:
                        _pn = int((_d.metadata or {}).get("page", _i))
                        pages.append((fn, _pn, t))
                        kinds.setdefault(fn, {})[str(_pn)] = _kind
            except SR.StrictProviderAttemptFailed:
                raise
            except Exception as e:
                log.warning("text read failed for %s: %s", fn, e)
    # A generated profile summary is not source text and has no reliable page.
    # Empty intake remains empty with diagnostics; it never becomes evidence.
    try:
        _COVERAGE_NOTES[session_id] = _cov
    except Exception:
        pass
    with _pages_memo_lock:
        # Bounded: one entry per (case, selection, file signature). A changed
        # document changes the signature, so a stale page set cannot be served.
        if len(_PAGES_MEMO) > 8:
            _PAGES_MEMO.clear()
            _PAGES_COV_MEMO.clear()
            _PAGES_KIND_MEMO.clear()
        if not _source_read_incomplete(_cov):
            _PAGES_MEMO[_sig] = list(pages)
            _PAGES_COV_MEMO[_sig] = list(_cov)
            _PAGES_KIND_MEMO[_sig] = kinds
        _PAGE_KINDS[session_id] = kinds
        _INVENTORY[session_id] = dict(_inv)
    return pages


# ── Security personnel evidence ──────────────────────────────────────────────
# A guard count may be reported only when the document labels it as security
# personnel. These are the terms that vouch for such a count; a CCTV/camera row
# never does, whatever numbers it carries.
_GUARD_LBL_RE = re.compile(
    r"\b(?:security\s*(?:guard|personnel|staff|man|men)s?|guards?|watch\s*m[ae]n|"
    r"watchman|chowkidar|security\s*deployment|manpower\s*deployed)\b", re.I)
# Anything that ends the guard window: the next unrelated topic. A count after
# one of these belongs to that topic, not to the guards.
_GUARD_STOP_RE = re.compile(
    r"(?:cctv|camera|dvr|nvr|fire\s*extinguisher|alarm|sprinkler|stock|invoice|"
    r"quantity|amount|sum\s*insured|lock|shutter|gate\s*pass)", re.I)
_GUARD_WIN_CHARS = 240


def _security_personnel_window(text: str) -> str:
    """The slice of the document that actually talks about security personnel.

    Empty when no guard label appears — and an empty window means no guard
    count is reported at all, which is the correct answer when the evidence
    does not support one.
    """
    t = str(text or "")
    out = []
    for m in _GUARD_LBL_RE.finditer(t):
        win = t[m.end(): m.end() + _GUARD_WIN_CHARS]
        stop = _GUARD_STOP_RE.search(win)
        if stop:
            win = win[:stop.start()]
        out.append(win)
    return "\n".join(out)


def _extract_jir_regex_fields(jir_full: str, fields: Dict[str, str]) -> Dict[str, str]:
    """Pure regex extraction from JIR text. Returns a dict of fields that
    should be merged into the main fields dict ONLY if the existing value is
    blank/N/A.

    Runs SYNCHRONOUSLY before the LLM thread to guarantee these fields are
    always extracted even if the LLM call times out.
    """
    out: Dict[str, str] = {}
    if not jir_full:
        return out
    jir_full = _flatten_markup(jir_full)   # cloud OCR returns HTML/md tables

    # Insured's Business — derive from JIR content
    if _is_blankish(fields.get("solar_insured_business")) or _is_blankish(fields.get("insured_business")):
        biz_key = "solar_insured_business" if "solar_insured_business" not in fields else "insured_business"
        # NOTE: the insured's business is a fact about the INSURED and is only
        # ever taken from a statement of their trade. It is deliberately NOT
        # derived from technology words appearing in the documents, nor from
        # the report's project type -- a case may mention "solar" for a hundred
        # reasons without the insured generating electricity. Only the
        # label-anchored value below is evidence.
        biz_m = re.search(r"Business\s*of\s*the\s*Insured\s*\n?\s*([^\n]{5,80})", jir_full, re.I)
        if biz_m:
            biz_val = biz_m.group(1).strip()
            if biz_val.lower() not in ("na", "n/a", "none"):
                existing_biz = out.get(biz_key, "")
                if existing_biz and biz_val.lower() not in existing_biz.lower():
                    pass  # keep our standardized label
                elif not existing_biz:
                    out[biz_key] = biz_val

    # Project Capacity (AC/DC) — handle MULTIPLE formats:
    #   Format 1: "AC: 50 MW / DC: 65 MW"
    #   Format 2: "40MW / 48.3" (bare numbers, AC first then DC)
    #   Format 3: "Total Project Capacity (AC/DC)  40MW / 48.3"
    ac_m = dc_m = None
    cap_section_m = re.search(
        r"(?:Total\s*Project\s*Capacity|Capacity\s*\(AC\s*/\s*DC\)|Plant\s*Capacity)"
        r".{0,200}", jir_full, re.I | re.DOTALL)
    if cap_section_m:
        cap_ctx = cap_section_m.group(0)
        # Try explicit AC/DC labels first
        ac_m = re.search(r"\bAC[.:\-\s]{1,5}(\d+(?:\.\d+)?)\s*M[Ww]?", cap_ctx, re.I)
        dc_m = re.search(r"\bDC[.:\-\s]{1,5}(\d+(?:\.\d+)?)\s*M[Ww]?", cap_ctx, re.I)
        # If no explicit labels, try "NNmw / NN.N" format (AC first, DC second)
        if not (ac_m and dc_m):
            bare_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:MW)?\s*[/\\]\s*(\d+(?:\.\d+)?)", cap_ctx)
            if bare_m:
                ac_val = bare_m.group(1)
                dc_val = bare_m.group(2)
                out["solar_project_capacity"] = f"AC - {ac_val} MW / DC - {dc_val} MW"
    if not (ac_m or dc_m) and "solar_project_capacity" not in out:
        ac_m = re.search(r"\bAC[.:\-\s]{1,5}(\d+(?:\.\d+)?)\s*M[Ww]", jir_full)
        dc_m = re.search(r"\bDC[.:\-\s]{1,5}(\d+(?:\.\d+)?)\s*M[Ww]", jir_full)
    if ac_m and dc_m and "solar_project_capacity" not in out:
        out["solar_project_capacity"] = f"AC - {ac_m.group(1)} MW / DC - {dc_m.group(1)} MW"
    elif ac_m and _is_blankish(fields.get("solar_project_capacity")) and "solar_project_capacity" not in out:
        out["solar_project_capacity"] = f"{ac_m.group(1)} MW"
    elif dc_m and _is_blankish(fields.get("solar_project_capacity")) and "solar_project_capacity" not in out:
        out["solar_project_capacity"] = f"{dc_m.group(1)} MW"

    # Commissioning Date — support MULTIPLE date formats:
    #   DD/MM/YYYY, DD-MM-YYYY, DD-MON-YYYY (e.g. "01-APR-2016"), DD.MM.YYYY
    #   Also handles multi-line gap (label → note → actual date)
    if _is_blankish(fields.get("solar_commissioning_date")):
        # Try DD-MON-YYYY first (e.g. "01-APR-2016")
        cdm2 = re.search(
            r"(?:commissioning|starting|date.{0,10}start)[\s\S]{0,80}?"
            r"(\d{1,2}[-/\.][A-Z]{3,9}[-/\.]\d{2,4})", jir_full, re.I)
        if cdm2:
            out["solar_commissioning_date"] = cdm2.group(1).strip()
        else:
            # Try DD/MM/YYYY or DD-MM-YYYY
            cdm = re.search(
                r"(?:commissioning|starting|date.{0,10}start)[\s\S]{0,80}?"
                r"(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})", jir_full, re.I)
            if cdm:
                out["solar_commissioning_date"] = cdm.group(1).strip()

    # AKG Ref No
    if _is_blankish(fields.get("akg_ref")):
        rm = re.search(r"(?:AKG|Ref\.?\s*No\.?)[/\s]*([A-Z]{2}/\d{2}-\d{2}/\d{3,5})",
                       jir_full, re.I)
        if rm:
            out["akg_ref"] = f"AKG/{rm.group(1)}"
        else:
            rm2 = re.search(r"AKG[/\\]([A-Z]{2}[/\\]\d{2}-\d{2}[/\\]\d{3,5})",
                            jir_full, re.I)
            if rm2:
                out["akg_ref"] = f"AKG/{rm2.group(1)}"
            else:
                rm3 = re.search(r"(?:AKG\s*)?Ref\.?\s*No\.?\s*[:\-]?\s*"
                                r"((?:[A-Z]{2}/)?\d{2}-\d{2}/\d{3,5})",
                                jir_full, re.I)
                if rm3:
                    val = rm3.group(1).lstrip("/")
                    out["akg_ref"] = (f"AKG/{val}" if not val.upper().startswith("AKG")
                                       else val)

    # Security details - look for "Security Arrangements made for the project site"
    # or "Security Details" — both common JIR formats
    sec_line_m = re.search(
        r"Security\s*(?:Arrangements?|Details?)[^:\n]*[:\-]?\s*([^\n]{0,800})",
        jir_full, re.I)
    sec_line = sec_line_m.group(1).strip() if sec_line_m else ""

    # Total / Day / Night counts, read ONLY from the window that a security-
    # PERSONNEL label opens. Searching the whole JIR made any "Total - N"
    # anywhere in the document the guard count — a CCTV row, a stock table or
    # an invoice total all qualified — so a number that says nothing about
    # guards was printed as "Security Guards: Total: N". A count is guard
    # evidence only when a guard label vouches for it.
    _guard_win = _security_personnel_window(jir_full)
    total_m = re.search(r"Total\s*[-:]?\s*(\d+)", _guard_win, re.I) if _guard_win else None
    day_m = re.search(r"Day\s*[-:]?\s*(\d+)", _guard_win, re.I) if _guard_win else None
    night_m = re.search(r"Night\s*[-:]?\s*(\d+)", _guard_win, re.I) if _guard_win else None

    # security_arrangement_name: the actual name/agency, NOT a count
    if _is_blankish(fields.get("security_arrangement_name")):
        if sec_line:
            # Strip out Total/Day/Night/CCTV — leave only the agency name
            nm = re.sub(r"\bTotal\s*[-:]?\s*\d+", "", sec_line, flags=re.I)
            nm = re.sub(r"\bDay\s*[-:]?\s*\d+", "", nm, flags=re.I)
            nm = re.sub(r"\bNight\s*[-:]?\s*\d+", "", nm, flags=re.I)
            nm = re.sub(r"\bCCTV.*$", "", nm, flags=re.I)
            nm = re.sub(r"\s{2,}", " ", nm).strip(" ,-/")
            # Reject if it's just a number or "Total" word
            if nm and len(nm) >= 3 and not nm.isdigit() and not re.match(r"^total\s*[-:]?\s*\d+$", nm, re.I):
                out["security_arrangement_name"] = nm
        # If still blank and we have agency name elsewhere (KEDAR SECURITY SERVICES style)
        if "security_arrangement_name" not in out:
            agency_m = re.search(
                r"(?:Security\s*Agency|Agency\s*Name)\s*[:\-]?\s*([A-Z][A-Z0-9 \.\-&]{2,80})",
                jir_full, re.I)
            if agency_m:
                out["security_arrangement_name"] = agency_m.group(1).strip()

    # security_guards: "Day: 28, Night: 39" — preferred when day/night counts available
    if _is_blankish(fields.get("security_guards")):
        if day_m and night_m:
            out["security_guards"] = f"Day: {day_m.group(1)}, Night: {night_m.group(1)}"
        elif total_m and (day_m or night_m):
            parts = [f"Total: {total_m.group(1)}"]
            if day_m: parts.append(f"Day: {day_m.group(1)}")
            if night_m: parts.append(f"Night: {night_m.group(1)}")
            out["security_guards"] = ", ".join(parts)
        elif total_m:
            out["security_guards"] = f"Total: {total_m.group(1)}"

    if _is_blankish(fields.get("cctv_detail")):
        # Preserve the complete source line, including negative functionality
        # or footage status after a camera count. A character cap can cut 'not'.
        cctv_m = re.search(r"^[^\n]*\bCCTV\b[^\n]*", jir_full, re.I | re.M)
        if cctv_m:
            cctv_val = re.sub(r"^CCTV\s*(?:Camera)?\s*[:\-]?\s*", "", cctv_m.group(0).strip(), flags=re.I).strip()
            if cctv_val and not re.fullmatch(r'N/?A', cctv_val, re.I):
                out['cctv_detail'] = cctv_val

    # JIR's literal "Cause of loss" line
    if _is_blankish(fields.get("cause_of_loss_short")):
        clm = re.search(r"Cause\s*of\s*[Ll]oss\s*[:\-]?\s*([^\n]{3,80})",
                        jir_full, re.I)
        if clm:
            short = re.sub(r"\s+", " ", clm.group(1)).strip(" -:,;")
            if short and len(short) >= 3:
                out["cause_of_loss_short"] = short

    # Affected Item — derive from JIR's cause/description
    if _is_blankish(fields.get("affected_item_name")):
        # Look for "Inverters Alarm & make: Block 4 Inverter 3 & ABB"
        inv_m = re.search(r"Inverter(?:s?\s*(?:Alarm|make|No))?\s*[&:]\s*(?:Block\s*\d+\s*)?([^\n&]{3,40})", jir_full, re.I)
        if inv_m:
            item_val = inv_m.group(0).strip()
            # Clean to just "Inverter-N"
            inv_num = re.search(r"Inverter[\s\-]*(\d+)", item_val, re.I)
            if inv_num:
                out["affected_item_name"] = f"Inverter-{inv_num.group(1)}"
        if "affected_item_name" not in out:
            # Look in cause_of_loss line for affected item
            cause_line = out.get("cause_of_loss_short", "")
            inv_m2 = re.search(r"(Inverter[\s\-]*\d+)", cause_line, re.I)
            if inv_m2:
                out["affected_item_name"] = inv_m2.group(1).strip()
            else:
                # Generic: "Cable", "Module", "Panel", "Transformer" keywords
                for pattern, label in [
                    (r"\b(DC\s*Cable|HT\s*Cable|LT\s*Cable)s?\b", None),
                    (r"\b(Solar\s*(?:Module|Panel))s?\b", None),
                    (r"\b(Transformer)\b", None),
                    (r"\b(Inverter)\b", None),
                ]:
                    pm = re.search(pattern, jir_full, re.I)
                    if pm:
                        out["affected_item_name"] = label or pm.group(1)
                        break

    # Held In Presence — look in MOM section for "Persons Present" table
    if _is_blankish(fields.get("held_in_presence_of")):
        # Pattern 1: "Persons Present\nDesignation\nRepresenting\nNAME\nDESIGNATION"
        ppm = re.search(r"Persons?\s*Present\s*\n(?:Designation\s*\n)?(?:Representing\s*\n)?"
                        r"\s*([A-Z][A-Za-z\s\.\-]+?)\s*\n\s*([A-Za-z][A-Za-z\s\.\-]+?)(?:\s*\n|$)",
                        jir_full, re.I)
        if ppm:
            name = ppm.group(1).strip()
            desig = ppm.group(2).strip()
            out["held_in_presence_of"] = f"Mr. {name} ({desig})"
        else:
            # Pattern 2: "Insured Representative Name & Designation\nNAME (DESIGNATION)"
            rpm = re.search(r"(?:Insured\s*)?Representative\s*(?:Name\s*)?(?:&|and)\s*Designation\s*\n\s*"
                            r"([A-Z][^\n]{3,60})", jir_full, re.I)
            if rpm:
                rep_val = rpm.group(1).strip()
                # Format: "R. HARISH (Deputy manager)" or "R. HARISH Deputy manager"
                rep_m = re.match(r"([A-Z][A-Za-z\s\.\-]+?)\s*[\(\-]\s*(.+?)[\)\s]*$", rep_val)
                if rep_m:
                    out["held_in_presence_of"] = f"Mr. {rep_m.group(1).strip()} ({rep_m.group(2).strip()})"
                else:
                    out["held_in_presence_of"] = f"Mr. {rep_val}"

    # Insured address from JIR — more complete than OCR-fragmented policy text
    if _is_blankish(fields.get("_jir_insured_address")):
        addr_m = re.search(r"Insured\s*Name\s*&\s*Address\s*\n?\s*"
                           r"[A-Z][A-Z\s\.]+(?:PVT|PRIVATE|LTD|LIMITED)[^\n]*\n?\s*,?\s*"
                           r"([^\n]{10,150})", jir_full, re.I)
        if addr_m:
            out["_jir_insured_address"] = addr_m.group(1).strip(" ,.")

    # ── WTG-SPECIFIC PROJECT FIELDS ──────────────────────────────────────────
    wtg_field_map = [
        (r"Total\s*Wind\s*Power\s*Project\s*Capacity\s*\n?\s*([^\n]{3,40})", "wtg_total_capacity"),
        (r"Date\s*of\s*Commissioning\s*(?:of\s*Project)?\s*\n?\s*(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}|\d{1,2}\s+\w+\s+\d{4})", "wtg_commissioning_date"),
        (r"No\s*\.?\s*of\s*Wind\s*(?:Mills?|Turbines?)\s*\n?\s*(\d+)", "wtg_total_nos"),
        (r"Rating\s*of\s*individual\s*Wind\s*(?:Mills?|Turbines?)\s*\n?\s*([^\n]{3,30})", "wtg_affected_capacity"),
        (r"O&M;?\s*Contractor\s*\n?\s*([^\n]{3,60})", "wtg_oam_contractor"),
        (r"Sr\s*no\s*of\s*Wind\s*Mill\s*\(Affected\)\s*\n?\s*([^\n]{3,50})", "wtg_affected_serial"),
        (r"Item\s*Affected\s*of\s*WTG\s*\n?\s*([^\n]{3,80})", "wtg_affected_item"),
    ]
    for pat, fkey in wtg_field_map:
        if _is_blankish(fields.get(fkey)):
            m_wtg = re.search(pat, jir_full, re.I)
            if m_wtg:
                val = m_wtg.group(1).strip()
                if val and val.upper() not in ("NA", "N/A", "-"):
                    out[fkey] = val

    # WTG windmill location — get real geographic address not WTG serial
    if _is_blankish(fields.get("wtg_location")):
        # From policy comments field containing "Risk location address - WTG Location no ..."
        loc_m = re.search(r"Risk\s*location\s*address\s*[-:]\s*(?:WTG\s*Location\s*[Nn]o\.?\s*\w+,?\s*)?"
                          r"(Khasra[^\n]{5,200})", jir_full, re.I)
        if not loc_m:
            loc_m = re.search(r"Site\s*/\s*State\s*\n?\s*([^\n]{5,80})", jir_full, re.I)
        if loc_m:
            out["wtg_location"] = loc_m.group(1).strip()

    # ── AFFECTED ITEM NAME: fix "of WTG" / blank garbage from label OCR ───
    current_ai = fields.get("affected_item_name", "").strip()
    if _is_blankish(current_ai) or re.match(r"^(?:of\s+WTG|of\s+Solar|N/A|NA)$", current_ai, re.I):
        ia_m = re.search(r"Item\s*Affected\s*of\s*WTG\s*\n?\s*([^\n]{3,80})", jir_full, re.I)
        if ia_m:
            out["affected_item_name"] = ia_m.group(1).strip()
        else:
            ia_m2 = re.search(r"Items?\s*(?:Stolen|Damaged|Affected)\s*[:\-]?\s*([^\n]{3,80})", jir_full, re.I)
            if ia_m2:
                out["affected_item_name"] = ia_m2.group(1).strip()

    # ── OBSERVATION AND FINDINGS from JIR "Observations & Findings" section ──
    if _is_blankish(fields.get("observation_and_findings")):
        obs_m = re.search(
            r"Observations?\s*&?\s*Findings?\s*:?\s*\n([\s\S]{50,3000}?)"
            r"(?=\nList\s*of\s*Documents|\nSigned\s*By|\nDate\s*of\s*Survey|\Z)",
            jir_full, re.I)
        if obs_m:
            raw_obs = obs_m.group(1).strip()
            sentences = re.split(r"(?<=[.!?])\s+", raw_obs)
            bullets = "\n".join(f"• {s.strip()}" for s in sentences if len(s.strip()) > 10)
            if bullets:
                out["observation_and_findings"] = bullets

    # ── LOCATION CLEANUP: strip WTG serial prefix from location values ───────
    # "AK052 Wind Turbine Generator Site, Akal Village..." → "Akal Village, ..."
    for loc_key in ("location_of_loss", "place_held_at"):
        loc_v = fields.get(loc_key, "")
        if loc_v:
            cleaned = re.sub(
                r"^[A-Z]{1,3}\d{3,5}\s+(?:Wind\s*Turbine\s*Generator\s*Site,?\s*|WTG\s*Site,?\s*)",
                "", loc_v, flags=re.I).strip()
            if cleaned and cleaned != loc_v:
                out[loc_key] = cleaned

    return out


def _resolve_full_address(fields: Dict[str, str], all_pages: list) -> None:
    """v23-final-v4: Multi-strategy address resolver.
    Finds insured premises address from any policy format (Bajaj, SBI, ICICI, etc.)
    Every extracted address is passed through _strict_addr_clean to remove garbage.
    Populates: insured (address part), location_of_loss, solar_risk_location,
    risk_location, place_held_at.
    """
    full_text = "\n".join(t for _, _, t in all_pages)
    best_address = ""

    # Strategy A: "Site of Erection (Risk Location Address)" - SBI EAR
    s = re.search(
        r"(?:Site\s+of\s+Erection|Risk\s+Location\s+Address|Site\s+Address)"
        r"\s*\(?[^)\n]*\)?\s*[:\-]?\s*\n?\s*"
        r"([A-Z][^\n]{15,400}?\d{6})",
        full_text, re.I)
    if s:
        _addr = _strict_addr_clean(s.group(1))
        if _addr and len(_addr) > len(best_address):
            best_address = _addr

    # Strategy B: "Insured Address <ADDR>" inline (Bajaj Burglary, Bajaj IAR)
    if not best_address or len(best_address) < 30:
        s = re.search(
            r"Insured\s*Address\s*\n?\s*"
            r"([A-Z][^\n]{15,400}?\d{6})",
            full_text, re.I)
        if s:
            _addr = _strict_addr_clean(s.group(1))
            if _addr and len(_addr) > len(best_address):
                best_address = _addr

    # Strategy C: "Insured Address" multi-line tabular (Bajaj IAR wrap)
    if not best_address or len(best_address) < 30:
        s = re.search(
            r"Insured\s*Address\s*\n?\s*"
            r"([A-Z][^\n]{10,300}\n[^\n]{3,200}\n?[^\n]{0,200})",
            full_text, re.I)
        if s:
            _raw = s.group(1)
            # Cap at pincode
            pc = re.search(r"\d{6}", _raw)
            if pc:
                _raw = _raw[:pc.end()]
            _addr = _strict_addr_clean(_raw)
            if _addr and len(_addr) > len(best_address):
                best_address = _addr

    # Strategy D: "Permanent Address" tabular with State/City/Pincode (SBI EAR + Bajaj proposals)
    if not best_address or len(best_address) < 30:
        sec_m = re.search(
            r"(?:Permanent\s*Address|Mailing\s*Address)\s*\n([\s\S]{0,2000})",
            full_text, re.I)
        if sec_m:
            body = sec_m.group(1)
            addr_line = ""
            for line in body.split("\n"):
                ls = line.strip()
                if not ls or len(ls) < 15:
                    continue
                if "/" in ls or ls.endswith(":"):
                    continue
                if re.match(r"^(?:State|City|Area|Pincode|Street|Locality|Landmark|Nationality|Date|Flat|House|Floor)\b", ls, re.I):
                    continue
                # Real address: comma-separated parts + caps
                if ls.count(",") >= 1 and re.search(r"[A-Z]{3,}", ls):
                    addr_line = ls
                    break
            if addr_line:
                state = re.search(r"^\s*State\s+([A-Z][A-Z\s]{2,30}?)\s*$", body, re.I | re.M)
                city = re.search(r"^\s*City\s+([A-Z][A-Z\s]{2,30}?)\s*$", body, re.I | re.M)
                pin = re.search(r"^\s*Pincode\s+(\d{6})\s*$", body, re.I | re.M)
                parts = [addr_line]
                if city: parts.append(city.group(1).strip())
                if state: parts.append(state.group(1).strip())
                if pin: parts.append(pin.group(1).strip())
                _addr = _strict_addr_clean(", ".join(parts))
                if _addr and len(_addr) > len(best_address):
                    best_address = _addr

    # Strategy E: "Risk Location:" inline (Bajaj IAR Special Conditions)
    # Stop at Indian state name to avoid grabbing "State Bank of India" garbage
    if not best_address or len(best_address) < 30:
        s = re.search(
            r"Risk\s*Location\s*[:\-]\s*"
            r"([A-Z][^\n]+?(?:Rajasthan|Maharashtra|Karnataka|Tamil\s*Nadu|Gujarat|"
            r"Madhya\s*Pradesh|Andhra\s*Pradesh|Telangana|Kerala|Punjab|Haryana|"
            r"Uttar\s*Pradesh|West\s*Bengal|Bihar|Odisha|Orissa|Chhattisgarh|"
            r"Chattisgarh|Jharkhand|Assam|Goa|Himachal|Uttarakhand|Delhi)"
            r"(?:\s*[-,]\s*\d{6})?)",
            full_text, re.I)
        if s:
            _addr = _strict_addr_clean(s.group(1))
            if _addr and len(_addr) > len(best_address):
                best_address = _addr

    # Strategy F: JIR insured address
    jir_addr = fields.get("_jir_insured_address", "")
    if jir_addr:
        _addr = _strict_addr_clean(jir_addr)
        if _addr and len(_addr) > len(best_address):
            best_address = _addr

    # Strategy G: Intimation email "Loss Site / Plant Address"
    s = re.search(r"(?:Loss\s*Site|Plant\s*Address|Site\s*Address)\s*[:\-]?\s*"
                  r"(?:C/O\s+[^\n,]+,?\s*)?([^\n]{15,300})", full_text, re.I)
    if s:
        _addr = _strict_addr_clean(s.group(1))
        if _addr and len(_addr) > len(best_address):
            best_address = _addr

    # Strategy H: "Correspondence Address" / "Insured Name & Address" with pincode
    if not best_address or len(best_address) < 30:
        s = re.search(
            r"(?:Correspondence\s*Address|Insured\s*(?:Name\s*)?(?:&|and)?\s*Address)\s*\n?\s*"
            r"([A-Z][^\n]{10,400}\d{6})", full_text, re.I)
        if s:
            _addr = _strict_addr_clean(s.group(1))
            if _addr and len(_addr) > len(best_address):
                best_address = _addr

    # Strategy I: Policy Risk Location table
    s = re.search(r"Risk\s*Location\s*\n\s*(?:Occupancy\s*\n\s*)?(?:Details[^\n]*\n\s*)?"
                  r"(?:Sum[^\n]*\n\s*)?(?:\d+\s*\n\s*)?"
                  r"([A-Za-z][^\n]{10,200}?\d{6})", full_text, re.I)
    if s:
        _addr = _strict_addr_clean(s.group(1))
        if _addr and len(_addr) > len(best_address):
            best_address = _addr

    if not best_address or len(best_address) < 10:
        return

    # Remove company name prefix if accidentally captured
    best_address = re.sub(r"^(?:C/O\s+)?[A-Z][A-Z\s\.]+(?:PVT|PRIVATE|LIMITED|LTD)[^\n,]*[,\s]+",
                          "", best_address, flags=re.I).strip(" ,.")
    if not best_address or len(best_address) < 10:
        return

    # Propagate to ALL location fields including risk_location (Section 5)
    for loc_key in ("location_of_loss", "solar_risk_location", "place_held_at",
                    "risk_location", "wtg_location", "erection_project_location"):
        existing = fields.get(loc_key, "")
        if _is_blankish(existing) or (existing and len(existing) < len(best_address) * 0.7):
            fields[loc_key] = best_address

    # Fix insured address if truncated/missing
    insured_val = fields.get("insured", "")
    if insured_val:
        lines = insured_val.split("\n")
        if len(lines) >= 1:
            company_name = lines[0].strip()
            existing_addr = "\n".join(lines[1:]).strip() if len(lines) > 1 else ""
            if _is_blankish(existing_addr) or len(existing_addr) < len(best_address) * 0.7:
                fields["insured"] = f"{company_name}\n{best_address}"


def _extract_insurer_claim_no(full_text: str, fields: Dict[str, str]) -> None:
    """Extract the actual insurer claim number — delegates to impl."""
    _extract_insurer_claim_no_impl(full_text, fields)


def _extract_co_insurer_highest_share(full_text: str) -> str:
    """
    Extract the insurer with the HIGHEST co-insurance share from policy.
    Returns "M/s. Name\\nAddress" or empty string.
    """
    if not full_text:
        return ""
    co_m = re.search(
        r"Co-?insurance\s*Details?\s*\n?([\s\S]{50,1500}?)(?=\n\s*(?:Site|Nature|Project|Period|From|Policy\s*(?:No|Number)|SECTION|$))",
        full_text, re.I)
    if not co_m:
        return ""
    co_block = co_m.group(1)
    entries = []
    lines = [l.strip() for l in co_block.split("\n") if l.strip()]
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r"^(.{5,80}?)\s*[-–]\s*(\d{1,3})\s*%", ln)
        if m:
            entries.append((m.group(1).strip(), int(m.group(2))))
        elif i + 1 < len(lines):
            pct_m = re.match(r"^[-–]\s*(\d{1,3})\s*%", lines[i + 1])
            if pct_m and len(ln) > 5:
                entries.append((ln, int(pct_m.group(1))))
                i += 1
        i += 1
    if not entries:
        return ""
    entries.sort(key=lambda x: x[1], reverse=True)
    top_name = entries[0][0]
    # Find address for this insurer from the document header (letterhead)
    name_words = [w for w in top_name.split()[:3] if len(w) > 3]
    addr = ""
    if name_words:
        addr_m = re.search(
            rf"({'|'.join(re.escape(w) for w in name_words[:2])})"
            r"[^\n]{0,120}\n"
            r"((?:Regd\.?\s*Office|Corporate\s*Office|Head\s*Office|Registered\s*Office|No\.|Plot|Floor|Tower)[^\n]{0,300}(?:\n[^\n]{5,150}){0,4})",
            full_text, re.I | re.DOTALL)
        if addr_m:
            raw_addr = addr_m.group(2).strip()
            addr_lines = [l.strip() for l in raw_addr.split("\n") if l.strip() and len(l.strip()) > 5
                          and not re.match(r"^[-–—]+$|sundaram\s*finance|ph:|email:|website:|irda|cin", l.strip(), re.I)]
            addr = "\n".join(addr_lines[:4])
    if top_name and addr:
        return f"M/s. {top_name}\n{addr}"
    elif top_name:
        return f"M/s. {top_name}"
    return ""


def _extract_insurer_from_policy_header(full_text: str) -> str:
    """
    Extract the PRIMARY insurer name + address from policy document header.
    Policy documents typically have the insurer's full name + address at the TOP
    of every page (letterhead). This is different from co-insurance participants.

    For co-insurance policies, the LEAD insurer (highest share) is the primary insurer.
    First tries co-insurance block for highest share, then falls back to letterhead.
    """
    # Try co-insurance highest share first
    co_insurer = _extract_co_insurer_highest_share(full_text)
    if co_insurer:
        return co_insurer

    # Fallback: extract from policy letterhead (first page header)
    # Common patterns: "XYZ INSURANCE CO. LIMITED\nRegd Office..."
    header_m = re.search(
        r"^([A-Z][A-Z\s&\.]+(?:INSURANCE|GENERAL|LIFE)[A-Z\s&\.]*(?:CO\.?\s*)?(?:LIMITED|LTD|PVT\.?\s*LTD\.?))\s*\n"
        r"((?:Regd|Registered|Corporate|Head)\.?\s*(?:Office)[^\n]{0,200})",
        full_text, re.I | re.M | re.DOTALL)
    if header_m:
        name = header_m.group(1).strip()
        addr = header_m.group(2).strip()
        return f"M/s. {name}\n{addr}"

    return ""


# ─────────────────────────────────────────────────────────────────────────────
# FSR Section 2 "Policy Particulars" — regex-based extractors (NO AI)
# ─────────────────────────────────────────────────────────────────────────────
#
# These extract: Co-Insurance Details (as table rows), Clauses, Warranties,
# Conditions, Exclusions, Covers/Add-on Covers. All STRICTLY from policy
# document text, returned as bullet lists or table rows.
# No LLM calls — pure regex/parse logic so they stay fast and predictable.
# Empty result is acceptable; nothing is fabricated.
# ─────────────────────────────────────────────────────────────────────────────

def _extract_co_insurance_table(policy_text: str) -> List[Dict[str, str]]:
    """Extract Co-Insurance share rows from policy text.

    Returns list of dicts: [{"sno":"1","insurer":"ITGI","percent":"60"}, ...]
    Adds a final Total row only if individual rows were found and they don't
    already include a Total. Empty list if no co-insurance block detected.
    """
    if not policy_text:
        return []
    # Find the co-insurance block — bounded by common section starts
    block_m = re.search(
        r"Co-?insurance\s*(?:Details?|Share|Schedule)?\s*\n?"
        r"([\s\S]{30,2000}?)"
        r"(?=\n\s*(?:Site\s*of|Nature\s*of|Project\s*Period|Period\s*of|Policy\s*(?:No|Number|Period)|"
        r"SECTION|Sum\s*Insured|Premium|GST|Total\s*Premium|Address|Risk\s*Location|$))",
        policy_text, re.I,
    )
    if not block_m:
        # Fallback: inline "insurer - NN%" mentions anywhere in the policy.
        # P0-B: this used to read policy_text[:8000], so a co-insurance
        # block printed further down the schedule was never seen. The
        # patterns below are all bounded, so scanning the whole text costs
        # nothing and cannot miss a share.
        block = policy_text
    else:
        block = block_m.group(1)

    entries: List[Tuple[str, float]] = []
    # Pattern A: "Insurer Name - 35%" or "Insurer Name 35%"
    for m in re.finditer(
        r"([A-Z][A-Za-z&\.\s/]{4,80}?(?:Insurance|Co\.?|Limited|Ltd)\.?)\s*[-–:]?\s*(\d{1,3}(?:\.\d{1,2})?)\s*%",
        block,
    ):
        nm = m.group(1).strip().rstrip(".,-")
        try:
            pct = float(m.group(2))
        except ValueError:
            continue
        if 0 < pct <= 100 and len(nm) >= 4:
            # de-dup by name
            if not any(e[0].lower() == nm.lower() for e in entries):
                entries.append((nm, pct))

    # Pattern B (fallback): "1. ITGI 60%" / "1) ITGI - 60%" / table-row style
    if not entries:
        for m in re.finditer(
            r"(?:^|\n)\s*\d+[\.\)]\s+([A-Z][A-Za-z&\.\s/]{2,60}?)\s*[-–:]?\s*(\d{1,3}(?:\.\d{1,2})?)\s*%",
            block,
        ):
            nm = m.group(1).strip().rstrip(".,-")
            try:
                pct = float(m.group(2))
            except ValueError:
                continue
            if 0 < pct <= 100 and len(nm) >= 2:
                if not any(e[0].lower() == nm.lower() for e in entries):
                    entries.append((nm, pct))

    # Pattern C: "Own Share: 100%" → single-insurer policy.
    # Extract the issuing insurer name from elsewhere in the document.
    if not entries:
        own_m = re.search(
            r"(?:Co[-\s]?[Ii]nsurance\s*Details?\s*)?Own\s+Share\s*[:\-]?\s*(\d{1,3}(?:\.\d{1,2})?)\s*%",
            policy_text, re.I,
        )
        if own_m:
            own_pct = float(own_m.group(1))
            # Find insurer name from policy letterhead/header
            # Company-agnostic: the first thing on the schedule that reads as
            # an insurer company name. No insurer is named in code -- a
            # hardcoded list is a hardcoded answer for every insurer outside it.
            insurer_name = ""
            for nm_m in re.finditer(
                r"([A-Z][A-Za-z&\.\s]+(?:General\s*)?Insurance\s+(?:Company\s+)?(?:Co\.\s*)?(?:Limited|Ltd|Pvt\.?\s*Ltd))",
                policy_text[:6000],
            ):
                cand = re.sub(r"\s+", " ", nm_m.group(1).strip())
                if len(cand) >= 10:
                    insurer_name = cand
                    break
            if not insurer_name:
                # Try simpler pattern — first Insurance Co Ltd / Limited in document
                nm_m = re.search(
                    r"([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,4}\s+Insurance(?:\s+Company)?\s+(?:Co\.?\s*)?(?:Limited|Ltd\.?))",
                    policy_text[:5000],
                )
                if nm_m:
                    insurer_name = nm_m.group(1).strip()
            if insurer_name:
                entries.append((insurer_name, own_pct))

    if not entries:
        return []

    # Skip an obviously already-included "Total" row in our detection list
    entries = [(n, p) for n, p in entries if "total" not in n.lower()]

    # Build output rows
    rows: List[Dict[str, str]] = []
    for i, (nm, pct) in enumerate(entries, start=1):
        # Format percentage: drop trailing .0
        pct_str = f"{pct:.2f}".rstrip("0").rstrip(".") + "%"
        rows.append({"sno": str(i), "insurer": nm, "percent": pct_str})

    # Append Total row only when multiple insurers (skip for sole insurer 100% case)
    total_pct = sum(p for _, p in entries)
    if rows and len(rows) > 1:
        total_str = f"{total_pct:.2f}".rstrip("0").rstrip(".") + "%"
        rows.append({"sno": str(len(rows) + 1), "insurer": "Total", "percent": total_str})

    return rows


def _extract_policy_section_block(policy_text: str, section_names: List[str]) -> str:
    """Extract a labeled block from a policy document.

    section_names: list of header variants to look for (e.g. ['CLAUSES','SPECIAL CLAUSES'])
    Returns the block content as bullet points (one per line, prefixed with ➤) or empty.

    Identifies the block by matching the header, then capturing text until the next
    similar all-caps section header or a known boundary.
    """
    if not policy_text:
        return ""
    # Boundary terminator: next ALL-CAPS section header line, or known terminators
    BOUNDARIES = [
        "WARRANTIES", "WARRANTY", "CONDITIONS", "CONDITION",
        "EXCLUSIONS", "EXCLUSION", "CLAUSES", "CLAUSE",
        "COVERS", "ADD-ON", "ADD ON", "ENDORSEMENTS",
        "DEDUCTIBLES", "EXCESS", "EXCESSES",
        "SUM INSURED", "PREMIUM", "POLICY PERIOD",
        "BASIS OF VALUATION", "SECTION I", "SECTION II",
        "SECTION III", "SCHEDULE", "ANNEXURE",
        "SIGNATURE", "AUTHORISED", "AUTHORIZED",
        "DECLARATION", "GENERAL CONDITIONS",
    ]
    # Build header pattern from given names
    name_pat = r"|".join(re.escape(n) for n in section_names)
    header_pat = rf"(?:^|\n)\s*(?:\d+\.\s*)?(?:{name_pat})\s*:?\s*\n"

    # Build terminator: any other section name from BOUNDARIES that's NOT in our search names
    other_boundaries = [b for b in BOUNDARIES
                        if not any(b.upper() == s.upper() for s in section_names)]
    boundary_pat = r"|".join(re.escape(b) for b in other_boundaries)
    end_pat = rf"(?=\n\s*(?:\d+\.\s*)?(?:{boundary_pat})\s*:?\s*\n)"

    m = re.search(header_pat + r"([\s\S]{20,8000}?)" + end_pat,
                  policy_text, re.I)
    if not m:
        # Try without end-boundary: capture next 2500 chars
        m = re.search(header_pat + r"([\s\S]{20,2500})",
                      policy_text, re.I)
    if not m:
        return ""

    block = m.group(1).strip()
    # Strip page footers/letterhead lines that re-appear inside long blocks
    lines = []
    for ln in block.split("\n"):
        s = ln.strip()
        if not s:
            continue
        # Drop letterhead / footer lines
        if re.match(
            r"^(?:Regd\.?\s*Office|Corporate\s*Office|Head\s*Office|"
            r"Ph[\s\.:]|Email[\s\.:]|Website[\s\.:]|IRDA|CIN|GSTIN|PAN|"
            r"Page\s+\d+|©|\(Formerly|of\s+[A-Z]+\s+INSURANCE|"
            r"\—{2,}|\-{3,}|={3,})",
            s, re.I,
        ):
            continue
        # Drop just-numbers (page numbers)
        if re.fullmatch(r"\d{1,3}", s):
            continue
        lines.append(s)

    if not lines:
        return ""

    # Split into bullet-style entries. Many policies number their clauses
    # (1., 2., 3., a), b), c), i., ii., iii.) — we treat each numbered start
    # as a new bullet. Otherwise we keep paragraph breaks as bullets.
    bullets: List[str] = []
    current = ""
    bullet_starter = re.compile(
        r"^(?:\d+[\.\)]|[a-z][\.\)]|[ivx]+[\.\)]|•|➤|\-|\*)\s+", re.I)
    for ln in lines:
        if bullet_starter.match(ln):
            if current:
                bullets.append(current.strip())
            # Strip the bullet prefix; we add our own ➤
            current = re.sub(
                r"^(?:\d+[\.\)]|[a-z][\.\)]|[ivx]+[\.\)]|•|➤|\-|\*)\s+",
                "", ln, flags=re.I,
            )
        else:
            if current:
                current = current + " " + ln
            else:
                current = ln
    if current:
        bullets.append(current.strip())

    # If we ended up with nothing bullet-like, treat each non-trivial paragraph
    # as one bullet (split on double newlines in original block)
    if not bullets:
        paras = [p.strip() for p in re.split(r"\n\s*\n", block) if p.strip()]
        bullets = paras

    # Dedupe + keep meaningful (skip very short fragments)
    seen, final = set(), []
    for b in bullets:
        bn = re.sub(r"\s+", " ", b).strip()
        if len(bn) < 8:
            continue
        key = bn[:80].lower()
        if key in seen:
            continue
        seen.add(key)
        final.append(bn)

    if not final:
        return ""
    # NO CAP. A policy with 60 clauses has 60 clauses; the report prints
    # what the document says and the renderers wrap and flow.
    return "\n".join(f"➤ {b}" for b in final)


def _extract_named_clauses_block(
    policy_text: str,
    keyword_in_header: List[str],
    boundary_keywords: Optional[List[str]] = None,
    max_items: int = 10000,   # effectively no cap; see item 38
) -> str:
    """Generic extractor for Indian-style policy documents where each clause has
    its own named header in CAPS (often with a code like "RSA/C & E/EAR/008")
    followed by a body of text. Returns ➤-prefixed bullets.

    keyword_in_header: one of these words MUST appear in a header line for it to
        qualify (e.g. ["CLAUSE"], ["WARRANTY","WARRANTIES"]).
    boundary_keywords: terminate the block when ANY of these is seen as a
        standalone heading (default: cross-cutting policy section names).
    """
    if not policy_text:
        return ""
    boundary_keywords = boundary_keywords or [
        "SECTION I", "SECTION II", "SECTION III",
        "SCHEDULE", "ANNEXURE", "DECLARATION",
        "AUTHORISED SIGNATORY", "AUTHORIZED SIGNATORY",
        "SIGNATURE", "FOR AND ON BEHALF",
    ]

    # Find candidate header lines.
    # Heuristic: a "header" line is a line where:
    #   - 60%+ of letters are uppercase
    #   - It contains at least one of the keyword_in_header words
    #   - Length 8 to 150
    # Then capture body text until the NEXT such header (or boundary).
    lines = policy_text.split("\n")
    n = len(lines)

    def _is_header(ln: str) -> bool:
        s = ln.strip()
        if not (8 <= len(s) <= 200):
            return False
        # Reject letterhead/footer noise
        if re.search(r"page\s+\d+|email\s*[:\-]|website|irda|cin|gstin|©",
                     s, re.I):
            return False
        # Must contain one of our keywords AS A WHOLE WORD (not substring)
        kw_pattern = r"\b(?:" + "|".join(re.escape(k) for k in keyword_in_header) + r")\b"
        if not re.search(kw_pattern, s, re.I):
            return False
        # Mostly uppercase letters (60%+)
        letters = [c for c in s if c.isalpha()]
        if not letters:
            return False
        up_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
        if up_ratio < 0.55:
            return False
        # Avoid bullet-list items like "1. The due observance..."
        if re.match(r"^\d+\s*\.\s+[a-z]", s):
            return False
        # Reject very short dash-only or punctuation-noise lines
        if len(re.sub(r"[^A-Za-z]", "", s)) < 5:
            return False
        return True

    def _is_boundary(ln: str) -> bool:
        s = ln.strip()
        if not s:
            return False
        return any(bk.upper() in s.upper() for bk in boundary_keywords) and \
               len(s) <= 80

    # Collect (header_index, header_text)
    headers: List[Tuple[int, str]] = []
    for i, ln in enumerate(lines):
        if _is_header(ln):
            headers.append((i, ln.strip()))

    if not headers:
        return ""

    # For each header, capture body lines until the NEXT header or a boundary.
    bullets: List[str] = []
    seen_h = set()
    for h_idx, (li, htxt) in enumerate(headers):
        # Header canonicalization: strip leading codes like "RSA/C & E/EAR/008 - "
        clean_h = re.sub(
            r"^[A-Z0-9/&\s\.]+(?:\d{3,4})\s*[-–:]\s*",
            "", htxt,
        ).strip()
        # Strip trailing dashes / dots / colons
        title = (clean_h or htxt).strip(" .,-:—–")
        # Reject titles that are too short or pure punctuation
        if len(re.sub(r"[^A-Za-z]", "", title)) < 4:
            continue
        # Title-case-ish: keep all-caps, add nothing
        title_key = title[:60].lower()
        if title_key in seen_h:
            continue
        seen_h.add(title_key)

        # Body: from li+1 to next header_index or boundary
        next_li = headers[h_idx + 1][0] if h_idx + 1 < len(headers) else n
        body_lines = []
        for j in range(li + 1, next_li):
            bl = lines[j].strip()
            if not bl:
                continue
            if _is_boundary(bl):
                break
            # Skip page/letterhead noise
            if re.match(
                r"^(?:Regd\.?\s*Office|Corporate\s*Office|Head\s*Office|"
                r"Ph[\s\.:]|Email|Website|IRDA|CIN|GSTIN|PAN|MSME|"
                r"Page\s+\d+|©|\(Formerly|of\s+[A-Z]+\s+INSURANCE|"
                r"={3,}|\-{3,})",
                bl, re.I,
            ):
                continue
            if re.fullmatch(r"\d{1,3}", bl):  # bare page number
                continue
            body_lines.append(bl)

        body = " ".join(body_lines).strip()
        body = re.sub(r"\s+", " ", body)
        # NO TRUNCATION. This used to stop at 600 characters and append "..." --
        # which is how "The Policy is based on the assumption that continuous
        # process is being carried out in the plant" became an ellipsis. A
        # clause prints in full or not at all; the renderers wrap and flow.
        if not body:
            # Header-only clause — still include just the title
            bullets.append(f"<b>{title}</b>")
        else:
            bullets.append(f"<b>{title}:</b> {body}")
        if len(bullets) >= max_items:
            break

    if not bullets:
        return ""
    return "\n".join(f"➤ {b}" for b in bullets)


def _extract_schedule_label_value(
    policy_text: str,
    label_keywords: List[str],
    max_items: int = 10000,   # effectively no cap; see item 38
) -> str:
    """Extract label-value pairs from policy schedules where labels are in
    mixed-case followed by content (either on same line or next line).

    Handles BOTH styles globally — no policy-specific hardcoding:

    Style A (Bajaj Commercial Package — same line):
        Risk Covered Commercial Package Policy FOR Electric Generation Station
        Special Perils Earthquake, Stfi, & As per Attach Policy Wording
        Warranties Warranty : FEA warranty, Construction warranty, ...

    Style B (Bajaj Burglary — label on its own line):
        Subject to Clauses
        Warranties Excess- 5% ...

    Style C (label followed by colon + content):
        Special Conditions: It is hereby declared and agreed ...

    For each found label, captures content until the next known label or section
    boundary. Returns ➤-bulleted output.
    """
    if not policy_text:
        return ""

    # All known schedule labels — used to determine where one entry ends and the
    # next begins. Includes our target labels plus other common schedule fields.
    ALL_SCHEDULE_LABELS = [
        "Risk Covered", "Special Perils", "Special Inclusions",
        "Special Exclusions", "Subject to Clauses",
        "Warranties", "Warranty",
        "Special Conditions", "General Conditions",
        "Excess", "Deductible",
        "Comments", "Remarks", "Disclaimer",
        "Risk Category", "Cover Category", "Limit of Indemnity",
        "Sum Insured", "Premium", "Loading",
        "Operative Clause", "Definitions",
        "Bank RM", "Broker Code", "Broker Name", "Contact No",
        "SP/POSP", "Premium Collection",
        "Authorized Signatory", "Authorised Signatory",
        "Issuing Office", "Policy Wordings", "Policy Wording",
        "Scope of Cover",
    ]

    def _find_label_starts(text: str, kw: str) -> List[int]:
        """Find offsets where `kw` appears as a schedule label.
        A label must be at start-of-line (after \n or at offset 0) and followed
        by either:
          - a colon + space + content
          - whitespace + content (case-sensitive Capitalized content)
          - newline + content
        """
        offsets = []
        # Pattern: line-start + kw + (optional colon/dash) + space-or-newline + content
        # Capture the label position. Case-insensitive on label, but content must
        # look real (start with letter, digit, or punctuation we'd see in a value).
        # Avoid matching kw inside other words via \b lookbehind.
        pat = rf"(?:(?<=^)|(?<=\n))\s*({re.escape(kw)})\s*[:\-–]?\s*(?=[\w\(])"
        for m in re.finditer(pat, text, re.I):
            offsets.append(m.start(1))
        return offsets

    # Build ALL label occurrences (target + boundaries) so we know where each
    # value block ENDS (= start of the next label).
    all_label_positions: List[Tuple[int, str]] = []  # (offset, label)
    for kw in ALL_SCHEDULE_LABELS:
        for off in _find_label_starts(policy_text, kw):
            all_label_positions.append((off, kw))
    all_label_positions.sort()

    if not all_label_positions:
        return ""

    bullets: List[str] = []
    seen_labels = set()
    # Iterate only the labels the caller asked for
    target_lc = {kw.lower(): kw for kw in label_keywords}
    for i, (offset, lbl) in enumerate(all_label_positions):
        if lbl.lower() not in target_lc:
            continue
        if lbl.lower() in seen_labels:
            continue
        # End = start of next label (any) or +2000 chars or EOF
        end = min(offset + 2000, len(policy_text))
        for j in range(i + 1, len(all_label_positions)):
            next_off = all_label_positions[j][0]
            if next_off > offset + len(lbl) + 2:
                end = min(end, next_off)
                break

        # Capture text after the label keyword
        label_end = offset + len(lbl)
        content = policy_text[label_end:end]
        # Strip leading colon/dash/whitespace
        content = re.sub(r"^\s*[:\-–]?\s*", "", content)
        # Rejoin hyphenated words
        content = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", content)
        # Collapse multiline content to single space-separated text
        content = re.sub(r"\s+", " ", content).strip()
        # Strip trailing letterhead garbage if present
        content = re.split(
            r"\s+(?:Fax\s+no|Email[\s\.:]|Website[\s\.:]|IRDA|CIN|GSTIN|"
            r"Page\s+\d+|©|MSME|UDYAM|Demystify|Facebook|Linkedin|Twitter|"
            r"Give a Missed Call|SMS\s+'WORRY'|Say\s+Hi\s+on\s+WhatsApp)",
            content,
            maxsplit=1,
        )[0].strip()

        # Reject too short / pure punctuation / numbers only
        if len(content) < 10:
            continue
        if not re.search(r"[A-Za-z]{4,}", content):
            continue
        # Reject if content is itself just another label
        if content.lower().strip(" .:-") in target_lc:
            continue

        # NO TRUNCATION -- the schedule's own wording prints in full.

        bullets.append(f"<b>{lbl}:</b> {content}")
        seen_labels.add(lbl.lower())
        if len(bullets) >= max_items:
            break

    if not bullets:
        return ""
    return "\n".join(f"➤ {b}" for b in bullets)


def _strict_addr_clean(addr: str) -> str:
    """v23-final-v4: Strip ALL garbage from address fields.
    Used by insurer/insured/risk_location extractors before saving.
    Handles: CIN/UIN/Tel/Phone/Bank Details/Stamp Duty/Security Trustee garbage,
    PO Area artifacts, double commas, label-only lines.
    """
    if not addr or not addr.strip():
        return ""
    
    # Rule 1: Cut at FIRST occurrence of any junk terminator
    _TERMINATORS = (
        r"Bank\s*Details", r"\bCIN\b", r"\bUIN\b", r"\bGSTIN\b",
        r"Place\s*of\s*Supply", r"Mobile\s*No", r"\bEmail", r"Partner\s*ID",
        r"State\s*Bank\s*of\s*India", r"Security\s*Trustee", r"Stamp\s*Duty",
        r"Phone\s*No", r"\bFax\b", r"\bTel\.?\b", r"www\.", r"http",
        r"IRDA(?:I|N)?", r"MSME", r"\bPAN\s*No", r"\bGST\s*No",
        r"Company\s*GST", r"Company\s*PAN", r"Customer\s*ID", r"Receipt\s*No",
        r"Invoice\s*No", r"Premium\s*Computation", r"Generated\s*by",
        r"Date\s*of\s*Birth", r"Nationality", r"Aadhaar",
        r"Authorized\s*Signatory", r"Authorised\s*Signatory",
        r"For\s*&?\s*On\s*Behalf",
        # Document furniture, never an address: a "next line" that is really the
        # next PAGE (its running header and policy wording) when the text layer
        # reads one page per line.
        r"Page\s*\d+\s*(?:of|/)\s*\d+", r"\bCLAUSES?\b", r"\bEndorsements?\b",
        r"\bExclusions?\b", r"\bWarrant", r"\bTerrorism\b", r"\bCoverages?\b",
        r"Attached\s*to\s*and\s*forming",
    )
    for term in _TERMINATORS:
        addr = re.split(rf"\s*[IΙ|,]*\s*{term}", addr, flags=re.I)[0]
    
    # Rule 2: Cap at pincode + optional "(India)"
    # If pincode found, keep address up to pincode + India suffix if present
    pin_m = re.search(r"(\d{6})\s*(?:\(\s*India\s*\))?", addr)
    if pin_m:
        end_pos = pin_m.end()
        addr = addr[:end_pos]
    
    # Rule 3: Strip "PO Area - -", "PO Area: -", " - - " patterns
    addr = re.sub(r"PO\s*Area\s*[-:]\s*[-,.\s]+", "", addr, flags=re.I)
    addr = re.sub(r"\s*[-]\s*[-]\s*[-,]*", " ", addr)
    
    # Rule 4: Reject lines that are just label fragments (contain "/")
    # Split into lines, keep only address-like lines, rejoin
    if "\n" in addr:
        lines = []
        for line in addr.split("\n"):
            ls = line.strip()
            if not ls or len(ls) < 3:
                continue
            # Reject label-only lines: contain "/", end with colon, are pure labels
            if "/" in ls and not re.search(r"\d", ls):
                continue
            if ls.endswith(":") or ls.endswith("?"):
                continue
            if re.match(r"^(?:State|City|Area|Pincode|Street|Locality|Landmark|Flat\s*No|House\s*No|Building\s*No|Date|Nationality)\s*$", ls, re.I):
                continue
            lines.append(ls)
        addr = ", ".join(lines)
    
    # Rule 5: Collapse double commas, double spaces
    addr = re.sub(r",\s*,+", ",", addr)
    addr = re.sub(r"\s{2,}", " ", addr)
    addr = re.sub(r"\s+,", ",", addr)
    addr = re.sub(r",\s*$", "", addr)
    
    return addr.strip(" ,.")


def _normalize_lengths_to_km(text: str) -> str:
    """v23-final: Convert lengths in metres → km when value >= 1000.
    Only touches metre/meter/mtr/m units. NEVER touches mm.
    Examples:
      "1500 mtr" → "1.5 km"
      "5970 metres" → "5.97 km"
      "500 m" → "500 m" (under 1000, kept)
      "4 sq.mm" → "4 sq.mm" (mm preserved)
    """
    if not text:
        return text
    def _conv(m):
        try:
            val = float(m.group(1).replace(",", ""))
            unit = m.group(2).lower()
            if "mm" in unit:
                return m.group(0)
            if val >= 1000:
                km_val = val / 1000.0
                if km_val == int(km_val):
                    return f"{int(km_val)} km"
                return f"{km_val:g} km"
            return m.group(0)
        except (ValueError, IndexError):
            return m.group(0)
    pattern = re.compile(
        r"\b(\d+(?:[.,]\d+)?)\s*(metres?|meters?|mtr\.?|m)(?![mwa-z])",
        re.I)
    return pattern.sub(_conv, text)


def _pick_richest(*candidates: str) -> str:
    """Pick the extraction result that has the most ➤ bullets (richest content).
    All candidates are ➤-bulleted strings or empty. Empty results are skipped.
    """
    valid = [c for c in candidates if c and c.strip()]
    if not valid:
        return ""
    return max(valid, key=lambda s: s.count("➤"))


def _clean_section_bleed(text: str, section_type: str) -> str:
    """Remove bullets leaked from adjacent policy sections.
    section_type: 'warranties','exclusions','conditions','clauses','covers'
    """
    if not text or not text.strip():
        return text
    _CROSS = {
        "warranties": [
            r"\bexclusion\b(?!.*warrant)", r"\bexcluded\b", r"\bCL\s*380\b",
            r"\bNMA\s*\d{4}\b", r"\bcyber\s*risk\s*exclusion\b",
            r"\binfectious\s*disease", r"\bcommunicable\s*disease",
            r"\bcoronavirus", r"\bcovid", r"\bsanction\s*(?:and\s*)?limitation\b",
            r"\bFor\s*&?\s*On\s*Behalf\s*of\b", r"\bAuthoris?ed\s*Signatory\b",
            r"\bStamp\s*Duty\b", r"\bAll\s*terms\s*and\s*con-?\s*$",
        ],
        "exclusions": [r"\bwarranted?\b(?!.*exclud)", r"\bwarranties\b(?!.*exclud)"],
        "conditions": [r"\bwarranted?\b(?!.*condition)", r"\bexclusion\b(?!.*condition)"],
        "clauses": [], "covers": [],
    }
    bad_pats = _CROSS.get(section_type, [])
    if not bad_pats:
        return text
    lines = text.split("\n")
    clean = [ln for ln in lines if ln.strip() and not any(re.search(bp, ln.strip(), re.I) for bp in bad_pats)]
    result = "\n".join(clean)
    return result if result.strip() else text


def _extract_clauses(policy_text: str) -> str:
    """Extract clauses from policy → bulleted text. Returns richest result
    across three extraction strategies (no policy-format hardcoding)."""
    return _pick_richest(
        _extract_schedule_label_value(
            policy_text,
            label_keywords=["Subject to Clauses", "Clauses"],
        ),
        _extract_named_clauses_block(
            policy_text,
            keyword_in_header=["CLAUSE"],
        ),
        _extract_policy_section_block(
            policy_text, ["CLAUSES", "SPECIAL CLAUSES", "POLICY CLAUSES"]
        ),
    )


def _extract_warranties(policy_text: str) -> str:
    """Extract WARRANTIES → richest of 3 strategies, cleaned of cross-section bleed."""
    raw = _pick_richest(
        _extract_schedule_label_value(policy_text, label_keywords=["Warranties", "Warranty"]),
        _extract_named_clauses_block(policy_text, keyword_in_header=["WARRANTY", "WARRANTIES", "WARRANTED"]),
        _extract_policy_section_block(policy_text, ["WARRANTIES", "WARRANTY", "POLICY WARRANTIES"]),
    )
    return _clean_section_bleed(raw, "warranties")


def _extract_conditions(policy_text: str) -> str:
    """Extract CONDITIONS → richest of 3 strategies, cleaned of bleed."""
    raw = _pick_richest(
        _extract_schedule_label_value(policy_text, label_keywords=["Special Conditions", "General Conditions", "Conditions", "Policy Conditions"]),
        _extract_named_clauses_block(policy_text, keyword_in_header=["CONDITION", "CONDITIONS"],
            boundary_keywords=["SECTION I", "SECTION II", "SCHEDULE", "ANNEXURE", "DECLARATION"]),
        _extract_policy_section_block(policy_text, ["CONDITIONS", "POLICY CONDITIONS", "SPECIAL CONDITIONS", "GENERAL CONDITIONS"]),
    )
    return _clean_section_bleed(raw, "conditions")


def _extract_exclusions(policy_text: str) -> str:
    """Extract EXCLUSIONS → richest of 3 strategies, cleaned of bleed."""
    raw = _pick_richest(
        _extract_schedule_label_value(policy_text, label_keywords=["Special Exclusions", "General Exclusions", "Exclusions", "Policy Exclusions"]),
        _extract_named_clauses_block(policy_text, keyword_in_header=["EXCLUSION", "EXCLUSIONS"]),
        _extract_policy_section_block(policy_text, ["EXCLUSIONS", "EXCLUSION", "POLICY EXCLUSIONS", "GENERAL EXCLUSIONS", "SPECIFIC EXCLUSIONS"]),
    )
    return _clean_section_bleed(raw, "exclusions")


def _extract_covers(policy_text: str) -> str:
    """Extract Covers / Add-on Covers / Extensions from policy → richest of three strategies."""
    return _pick_richest(
        _extract_schedule_label_value(
            policy_text,
            label_keywords=["Risk Covered", "Special Perils", "Scope of Cover",
                            "Covers", "Add-on Covers", "Extensions",
                            "Extension of Cover"],
        ),
        _extract_named_clauses_block(
            policy_text,
            keyword_in_header=["COVER", "EXTENSION", "ENDORSEMENT"],
        ),
        _extract_policy_section_block(
            policy_text, ["COVERS", "ADD-ON COVERS", "ADD ON COVERS",
                          "ADDITIONAL COVERS", "EXTENSIONS", "EXTENSION OF COVER",
                          "COVERAGE EXTENSIONS"]
        ),
    )


def _extract_co_insurance_as_text(policy_text: str) -> str:
    """Wrapper: extract co-insurance and return as JSON string so it can be
    stored in fields dict like other multi-row data (e.g. si_ai_rows).
    The frontend renders this as a table.
    """
    rows = _extract_co_insurance_table(policy_text)
    if not rows:
        return ""
    return json.dumps(rows)


def _extract_insurer_claim_no_impl(full_text: str, fields: Dict[str, str]) -> None:
    """Extract actual insurer claim number — private impl called from _extract_insurer_claim_no."""
    # Priority 0: the claim the correspondence registers under THIS case's policy
    # ("Claim Number X ... Policy No. Y" in one block). A case with two claims
    # under two policies gets its own policy's claim, never the other's -- and a
    # claim number paired with another policy is never borrowed by the patterns
    # below.
    from backend.rag.policy_particulars import claim_references, claim_for_policy, _norm_no
    refs = claim_references({"_case": [(1, full_text)]})
    n_pol = len({_norm_no(r["policy_no"]) for r in refs if r["policy_no"]}) or 1
    claim, _why = claim_for_policy(refs, fields.get("policy_no", ""), n_pol)
    if claim:
        fields["insurer_claim_no"] = claim
        return
    if any(r["policy_no"] for r in refs):
        return
    # Priority 1: Email Subject line format
    subj_m = re.search(
        r"Subject[:\s]+.*?(?:Claim\s*Number|Claim\s*No\.?)\s+"
        r"([A-Z]{1,3}-\d{2}-\d{4}-\d{4}-\d{8,12})",
        full_text, re.I)
    if subj_m:
        fields["insurer_claim_no"] = subj_m.group(1).strip()
        return
    
    # Priority 2: Auto-generated system email body — table format
    # "Claim Number\nOC-27-1401-4094-00000004"
    auto_m = re.search(
        r"Claim\s*Number\s*\n\s*([A-Z]{1,3}-\d{2}-\d{4}-\d{4}-\d{8,12})",
        full_text, re.I)
    if auto_m:
        fields["insurer_claim_no"] = auto_m.group(1).strip()
        return
    
    # Priority 3: Inline "Claim Number OC-..." in body text
    inline_m = re.search(
        r"[Cc]laim\s*[Nn]umber\s*[:\-]?\s*([A-Z]{1,3}-\d{2}-\d{4}-\d{4}-\d{8,12})",
        full_text)
    if inline_m:
        fields["insurer_claim_no"] = inline_m.group(1).strip()
        return

    # Priority 4: Long C-prefix (HDFC ERGO style)
    m = re.search(r"\b(C\d{10,20})\b", full_text)
    if m:
        fields["insurer_claim_no"] = m.group(1)
        return
    
    # Priority 5: Generic claim no — only if >= 12 chars (not email thread refs).
    # Public-sector insurers print '/'-separated numbers (e.g. 123456/11/2027/00001234);
    # the class used to stop at the first '/', so no such claim number was ever read.
    for m in re.finditer(r"(?:Claim\s*(?:No|Number|Ref)\.?\s*[:\-]?\s*)([A-Z0-9][A-Z0-9/\-]{11,40})",
                         full_text, re.I):
        val = m.group(1).strip().rstrip("/-")
        pol_no = fields.get("policy_no", "")
        if len(re.findall(r"\d", val)) >= 6 and _norm_no(val) != _norm_no(pol_no):
            fields["insurer_claim_no"] = val
            return


def _smart_excess_selection(full_text: str, fields: Dict[str, str], router=None) -> str:
    """Intelligently select the correct policy excess tier based on Sum Insured.
    
    Many policies have multiple excess/deductible tiers based on Sum Insured ranges:
    - <100 Cr: 5% min 5 lakhs
    - 100-1500 Cr: 5% min 10 lakhs
    - 1500-2500 Cr: 5% min 25 lakhs
    - >2500 Cr: 5% min 50 lakhs
    
    This function uses the Sum Insured value to pick the correct tier.
    Falls back to LLM if regex can't determine the right tier.
    """
    # Extract the excess/deductible section from policy
    excess_section = ""
    exc_m = re.search(r"(?:EXCESS|DEDUCTIBLES?)\s*(?:/\s*DEDUCTIBLES?)?\s*\n([\s\S]{50,3000}?)(?=\n\s*(?:All\s*the\s*Other|DETAILS\s*OF|SECTION|$))",
                      full_text, re.I)
    if exc_m:
        excess_section = exc_m.group(1)
    
    if not excess_section:
        return ""
    
    # Get total sum insured to determine which tier applies
    total_si = 0
    for si_key in ("sum_insured_md_fire", "sum_insured_table", "sum_insured_item"):
        si_val = fields.get(si_key, "")
        if si_val:
            digits = re.sub(r"[^\d.]", "", si_val)
            try:
                total_si = float(digits)
                break
            except:
                pass
    
    # Parse tiers from the excess section
    tiers = []
    # Match "2.1 Location having Sum Insured upto INR 100 Cr" → upper=100
    upto_pattern = re.finditer(
        r"(?:Location\s*having\s*Sum\s*Insured\s*)?"
        r"(?:upto|up\s*to)\s*(?:INR\s*)?(\d+)\s*(?:Cr|Crore)"
        r"[\s\S]{0,400}?"
        r"Material\s*Damage\s*[-:]\s*(\d+%\s*of\s*claim\s*amount[^\n]{0,100})",
        excess_section, re.I)
    for m in upto_pattern:
        upper = int(m.group(1))
        md_clause = m.group(2).strip()
        tiers.append((0, upper, md_clause))
    
    # Match "2.2 Location having Sum Insured above INR 100 Cr and up to INR 1500 cr"
    above_pattern = re.finditer(
        r"(?:Location\s*having\s*Sum\s*Insured\s*)?"
        r"above\s*(?:INR\s*)?(\d+)\s*(?:Cr|Crore)"
        r"(?:\s*(?:and\s*)?(?:up\s*to|upto)\s*(?:INR\s*)?(\d+)\s*(?:Cr|Crore))?"
        r"[\s\S]{0,400}?"
        r"Material\s*Damage\s*[-:]\s*(\d+%\s*of\s*claim\s*amount[^\n]{0,100})",
        excess_section, re.I)
    for m in above_pattern:
        lower = int(m.group(1))
        upper = int(m.group(2)) if m.group(2) else 99999
        md_clause = m.group(3).strip()
        tiers.append((lower, upper, md_clause))
    
    # Sort tiers by lower bound
    tiers.sort(key=lambda x: x[0])
    
    if tiers and total_si > 0:
        # Convert SI to crores
        si_crore = total_si / 10000000  # 1 crore = 10^7
        
        # Find matching tier
        for lower, upper, clause in tiers:
            if si_crore > lower and si_crore <= upper:
                return f"Material Damage - {clause}"
        # If SI exceeds all tiers, use the last one
        return f"Material Damage - {tiers[-1][2]}"
    
    # Fallback: just extract the first MD excess clause
    simple_m = re.search(
        r"Material\s*Damage\s*[-:]\s*(\d+%\s*of\s*claim\s*amount\s*subject\s*to\s*"
        r"(?:a\s*)?minimum\s*of\s*(?:(?:Rs\.?|INR)\s*)?[\d,\s]+(?:lakhs?|crore)?)",
        excess_section, re.I)
    if simple_m:
        return f"Material Damage - {simple_m.group(1).strip()}"
    
    # LLM fallback DISABLED — too expensive for a single field.
    # If regex couldn't find the right excess tier, return empty and
    # let the user fill it in the Report Builder UI.
    # Previously: router.complete() was called here costing ~$0.002 per report.
    
    return ""


def _normalize_email_case(val: str) -> str:
    """Fix email addresses that have wrong capitalization from OCR.
    e.g. 'Hunny.Gupta@hdfcergo.com' → 'hunny.gupta@hdfcergo.com'
    """
    if not val:
        return val
    lines = val.split("\n")
    result = []
    for line in lines:
        # Find email addresses and lowercase them
        line = re.sub(r'([A-Za-z0-9_.+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9-.]+)',
                      lambda m: m.group(1).lower(), line)
        result.append(line)
    return "\n".join(result)


def _filter_section8_bullets(text: str) -> str:
    """
    Filter Section 8 observation bullet points:

    1. PERSON NAMES → replace with role/designation reference.
       Company names are NOT affected — only individual persons.

    2. "NOT MENTIONED/PROVIDED in [our doc]" → remove entire bullet.
       Our-side docs: JIR, MOM, joint inspection report, minutes of meeting, LOR,
       survey report, intimation, available documents.

    3. BAD-LOOK INCOMPLETE POINTS → remove entire bullet:
       IOBET, data incomplete, exact reference not specified, requires clarification,
       not yet confirmed, discrepancy between figures, exact X not detailed, etc.
    """
    if not text:
        return text

    lines = text.split("\n")
    out_lines = []

    # Pattern 1: person name prefixes — full greedy match up to punctuation/end
    _PERSON_PREFIX = re.compile(
        r"\b(?:Mr\.?|Mrs\.?|Ms\.?|Shri|Smt\.?|Dr\.?|Sri\.?|Sh\.?)\s+"
        r"[A-Z][A-Za-z]{1,20}(?:\s+[A-Z][A-Za-z]{1,20}){0,3}(?=\s*[,;\.\(\)\-]|\s+(?:who|the|a|is|was|has|have|had|at|of|from|to|by|and|in)|$)",
        re.I
    )
    _STANDALONE_NAME = re.compile(
        r"\b([A-Z][a-z]{2,15})\s+([A-Z][a-z]{2,15}(?:\s+[A-Z][a-z]{2,15})?)\b"
    )
    _COMPANY_KEYWORDS = re.compile(
        r"\b(?:Ltd|Limited|Pvt|Private|Energy|Solar|Power|Insurance|Surveyors?|"
        r"Agency|Company|Corp|Corporation|Bank|Government|Ministry|Department|"
        r"Authority|Board|Commission|Station|Plant|Project|M/s)\b",
        re.I
    )

    # Pattern 2: "not X in [our document]"
    _OUR_DOCS = re.compile(
        r"\b(?:JIR|MOM|JIR/MOM|joint\s*inspection\s*report|minutes\s*of\s*meeting|"
        r"LOR|letter\s*of\s*receipt|survey\s*(?:report|documents?)|"
        r"intimation(?:\s*(?:email|letter|mail))?|available\s*documents?|"
        r"the\s*documents?|said\s*documents?)\b",
        re.I
    )
    _NOT_IN_DOC = re.compile(
        r"\b(?:not\s+(?:explicitly\s+)?(?:mentioned|found|provided|recorded|stated|"
        r"available|specified|documented|included|present|given|noted|detailed)|"
        r"no\s+(?:FIR|CCTV|police|claim)\s+(?:number|details?|information)\s+"
        r"(?:mentioned|found|provided|available|recorded|specified|given|noted)|"
        r"not\s+in\s+(?:the\s+)?(?:JIR|MOM|document)|"
        r"absent\s+from\s+(?:the\s+)?document)\b",
        re.I
    )

    # Pattern 3: bad-look incomplete phrases
    _BAD_PHRASES = re.compile(
        r"\b(?:IOBET|information\s+obtained.*being\s+enquired|to\s+be\s+submitted|"
        r"data\s+field\s+incomplete|exact\s+reference\s+(?:suffix\s+)?not\s+specified|"
        r"requires?\s+clarification\s+from|not\s+yet\s+confirmed\s+at|"
        r"discrepancy\s+between.*figures?|"
        r"exact\s+(?:make|model|serial|count|number|length|specification|suffix)"
        r"\s+(?:not\s+detailed|not\s+stated|not\s+confirmed|not\s+(?:available|provided))|"
        r"this\s+figure\s+may\s+represent|"
        r"\(exact\s+.{0,40}\s+not\s+(?:detailed|stated|confirmed|available|specified)\)|"
        r"not\s+available\s+(?:at\s+this\s+stage|in\s+the|from\s+the))\b",
        re.I
    )

    _ROLE_PATTERN = re.compile(r"\(([^)]{3,60})\)")
    _ROLE_KEYWORDS = re.compile(
        r"\b(?:manager|incharge|in.charge|engineer|supervisor|representative|director|"
        r"officer|head|contractor|deputy|assistant|operator|guard|security|"
        r"surveyor|assessor|inspector|consultant|technician|site\s*(?:in)?charge)\b",
        re.I
    )

    def _anonymize_name(line: str) -> str:
        """Replace person names in a bullet line with role references.
        Keeps the factual content but removes explicit person names."""
        # Extract role from parentheses if present, e.g. "(Site Incharge)", "(Deputy Manager)"
        role_m = _ROLE_PATTERN.search(line)
        role = role_m.group(1).strip() if role_m else ""
        if not role:
            rk = _ROLE_KEYWORDS.search(line)
            if rk:
                # Extract 1-3 words around role keyword
                words_after = line[rk.start():rk.end()+25].strip()
                role = re.split(r"[,;.\n]", words_after)[0].strip()

        replacement = f"the {role}" if role else "the insured's representative"

        # Strategy: remove the ENTIRE name match using a word-aware substitution.
        # The regex is kept simple — match prefix + words up to next non-name token.
        def _replace_name(m):
            return replacement

        cleaned = re.sub(
            r"\b(?:Mr\.?|Mrs\.?|Ms\.?|Shri|Smt\.?|Dr\.?|Sri\.?|Sh\.?)\s+"
            r"[A-Z][a-z]{1,20}(?:\s+[A-Z][a-z]{0,20}){0,3}",
            _replace_name,
            line,
            flags=re.I
        )

        # Remove double replacements
        cleaned = re.sub(
            re.escape(replacement) + r"\s+" + re.escape(replacement),
            replacement, cleaned
        )
        # Remove duplicate role phrases that appear twice: "the Site Incharge, Site Incharge"
        if role:
            cleaned = re.sub(
                re.escape(role) + r"\s*[,;]?\s*" + re.escape(role),
                role, cleaned, flags=re.I
            )
        # Remove "is Shri/Mr/etc..." fragments remaining after partial replacement
        cleaned = re.sub(
            r"(?:is|by|was|attended by)\s+(?:Shri|Mr\.?|Ms\.?|Mrs\.?)\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}",
            lambda m: m.group(0).split()[0] + " " + replacement,  # keep "is/by/was" + replacement
            cleaned, flags=re.I
        )
        # Remove empty parens
        cleaned = re.sub(r"\(\s*\)", "", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        return cleaned

    for line in lines:
        stripped = line.strip()
        if not stripped:
            out_lines.append(line)
            continue

        bm = re.match(r"^([➤•\-\*►▶]\s*)", stripped)
        bullet_prefix = bm.group(1) if bm else ""
        bullet_content = stripped[len(bullet_prefix):] if bm else stripped

        # Check 2: not mentioned in our doc → drop
        if _NOT_IN_DOC.search(bullet_content) and _OUR_DOCS.search(bullet_content):
            continue

        # Check 3: bad-look incomplete → drop
        if _BAD_PHRASES.search(bullet_content):
            continue

        # Check 1: person name → anonymize
        if _PERSON_PREFIX.search(bullet_content):
            bullet_content = _anonymize_name(bullet_content)
            line = bullet_prefix + bullet_content

        out_lines.append(line)

    return "\n".join(out_lines)


def _strip_doc_references(text: str) -> str:
    """
    Remove phrases like "As per JIR", "As per MOM", "As per intimation mail",
    "Not mentioned in JIR", "As per insured" from any field value.
    These internal document references should never appear in the final report.

    Allowed document references: Policy, FIR/Police.
    Blocked: JIR, MOM, Minutes of Meeting, Intimation (mail/email/letter), LOR.
    """
    if not text:
        return text

    # Pattern: "As per [blocked doc]" — remove the phrase OR the whole bullet if it's the main content
    BLOCKED_DOCS = r"(?:JIR|MOM|joint\s*inspection\s*report|minutes\s*of\s*meeting|" \
                   r"intimation(?:\s*(?:mail|email|letter))?|LOR|letter\s*of\s*receipt|" \
                   r"survey\s*report|the\s*survey|said\s*survey|our\s*survey)"

    # Remove "As per [doc]," type references inline
    text = re.sub(
        rf"(?:As\s*per\s*the?\s*{BLOCKED_DOCS}[,\s]*"
        rf"|Based\s*on\s*the?\s*{BLOCKED_DOCS}[,\s]*"
        rf"|According\s*to\s*the?\s*{BLOCKED_DOCS}[,\s]*"
        rf"|During\s*the?\s*(?:course\s*of\s*)?survey[,\s]*"
        rf"|In\s*the?\s*{BLOCKED_DOCS}[,\s]*)",
        "", text, flags=re.I)

    # Remove "as per insured" / "as per the insured"
    text = re.sub(r"[Aa]s\s*per\s*(?:the\s*)?[Ii]nsured[,\s]*", "", text)

    # Clean up double spaces and leading/trailing punctuation
    text = re.sub(r"\s{2,}", " ", text)
    text = re.sub(r"^[,\.\s]+", "", text)
    return text.strip()


def _apply_section8_filter(fields: Dict[str, str]) -> None:
    """Apply _filter_section8_bullets + _strip_doc_references to ALL section 8 content fields in-place."""
    for key in ("incident_in_brief", "cause_of_loss", "nature_extent_of_damage",
                "observation_and_findings", "our_observations", "provision_amount"):
        val = fields.get(key, "")
        if val:
            val = _filter_section8_bullets(val)
            val = _strip_doc_references(val)
            fields[key] = val


def _set_hardcoded_defaults(fields: Dict[str, str]) -> None:
    """Set standard hardcoded values for fields that have known defaults in ILA reports.
    These are editable in the UI but provide sensible starting values.
    """
    # Liability Under Policy — always "Under Verification" for ILA
    if _is_blankish(fields.get("liability_under_policy")):
        fields["liability_under_policy"] = "Under Verification"
    
    # Basis of Reserve — standard boilerplate
    if _is_blankish(fields.get("basis_of_reserve")):
        fields["basis_of_reserve"] = (
            "To be filled by user"
            # "As per estimate given in the intimation email & policy excess.\n"
            # "Note: - The reserve amount is subject to change upward and downward "
            # "after the restoration of the subject site and receipt of relevant and complete documents"
        )
    
    # Phase 10: no manufactured business-interruption line. "BI - Yet to be
    # ascertained" was appended to every intimated-loss value, and a fixed
    # sentence about an inverter (carried over from one old case) to every
    # reserve. Neither was extracted from the documents, so both are gone:
    # BI appears only where a document actually states it.


def _is_valid_si_amount(amt: str) -> bool:
    """Check if a Sum Insured amount is a real monetary value (>= 5 digits, i.e. 10,000+)."""
    if not amt:
        return False
    digits_only = re.sub(r"[^\d]", "", amt)
    # Must have at least 5 digits (>= 10,000)
    if len(digits_only) < 5:
        return False
    # Must contain at least one digit
    if not any(c.isdigit() for c in amt):
        return False
    # Reject if it's just text with no numbers
    if re.match(r"^[A-Za-z\s]+$", amt.strip()):
        return False
    return True


def _is_valid_si_description(desc: str) -> bool:
    """Check if a Sum Insured description is meaningful (not garbage/premium text)."""
    if not desc or len(desc.strip()) < 3:
        return False
    # Reject pure numbers
    if re.match(r"^[\d,\.\s]+$", desc.strip()):
        return False
    # Reject known garbage and PREMIUM patterns
    garbage_patterns = [
        r"^for\s+escalation\s+in",
        r"^loading\s+for",
        r"^special\s+discount",
        r"^base\s+premium",
        r"^additional\s+premium",
        r"^net\s+premium",
        r"^gross\s+premium",
        r"^total\s+premium",
        r"^premium\b",
        r"^stamp\s+duty",
        r"^service\s+tax",
        r"^gst\b",
        r"^cgst\b",
        r"^sgst\b",
        r"^igst\b",
        r"^\d+\s*$",
        r"^[=\+\-\*]+$",
    ]
    for gp in garbage_patterns:
        if re.match(gp, desc.strip(), re.I):
            return False
    # Also reject if description contains premium-related keywords
    if re.search(r"\bpremium\b|\bloading\b|\bdiscount\b|\bstamp\s*duty\b|\btax\b", desc, re.I):
        return False
    return True


def _window_text(text: str, size: int, overlap: int = 1200) -> List[str]:
    """Split text into overlapping windows on paragraph boundaries.

    P0-B: used wherever a prompt used to take `text[:N]`. The overlap keeps a
    row that straddles a boundary readable in at least one window; duplicates
    are harmless because every caller de-duplicates its rows.
    """
    text = text or ""
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = text.rfind("\n\n", start + size // 2, end)
            if cut > start:
                end = cut
        out.append(text[start:end])
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return out


def _json_array_rows_checked(raw: str) -> Tuple[List[Dict[str, Any]], bool]:
    """Rows from a JSON array answer, INCLUDING one the model was cut off in.

    P0-A: the old code matched r"\[[\s\S]*\]" and silently produced nothing
    when the closing bracket never arrived — a truncated answer lost every row
    it HAD written. Complete objects are recovered one by one instead.
    """
    if not raw:
        return [], False
    start = raw.find("[")
    if start < 0:
        return [], False
    body = raw[start:]
    try:
        end = body.rindex("]")
        data = json.loads(body[:end + 1])
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)], True
    except (ValueError, json.JSONDecodeError):
        pass
    rows: List[Dict[str, Any]] = []
    depth, buf, in_str, esc = 0, [], False, False
    for ch in body:
        if depth:
            buf.append(ch)
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            if not depth:
                buf = ["{"]
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads("".join(buf))
                    if isinstance(obj, dict):
                        rows.append(obj)
                except json.JSONDecodeError:
                    pass
    return rows, False


def _json_array_rows(raw: str) -> List[Dict[str, Any]]:
    """Compatibility diagnostic parser; final callers must use the checked form."""
    return _json_array_rows_checked(raw)[0]


# M-2 (2026-09-06) — the legacy SI recovery split is bounded, matching M-1 in
# `doc_repo`. Unbounded halving of an 18,000-char schedule window (18k -> 9k ->
# 4.5k -> 2.25k) is up to 15 calls for ONE top-level window. Depth 2 with a
# binary split is 1 + 2 + 4 = 7. Budget is per TOP-LEVEL SI window.
_SI_RECOVERY_MAX_DEPTH = 2
_SI_RECOVERY_MAX_CALLS = 7


def _ai_extract_sum_insured(policy_text: str, router,
                            notes: Optional[List[str]] = None
                            ) -> List[Dict[str, str]]:
    """
    Use AI to extract Sum Insured from ALL pages of policy.
    Returns EXACT description+amount pairs as they appear in the document.
    Deduplicates rows with same description+amount.
    """
    if not policy_text or not router:
        return []

    # Initialize containers for regex-extracted and AI-extracted rows
    regex_rows: List[Dict[str, str]] = []
    ai_rows: List[Dict[str, str]] = []

    # ── REGEX PRE-EXTRACTION: try to find SI rows from policy text directly ──
    # Pattern: "Section I : Material Damage (Fire)\n1,54,81,60,000.00"
    for rm in re.finditer(
        r"(Section\s*\w+\s*:\s*[^\n]{5,80})\s*\n\s*([\d,]{8,}\.\d{2})",
        policy_text, re.I):
        desc = rm.group(1).strip()
        amt = rm.group(2).strip()
        if desc and amt:
            regex_rows.append({"description": desc, "amount": amt})

    # Pattern: "Description ... Sum Insured" table rows
    for rm in re.finditer(
        r"([A-Z][A-Za-z\s\(\)\-/&]{5,80}?)\s{2,}([\d,]{8,}\.\d{2})",
        policy_text):
        desc = rm.group(1).strip()
        amt = rm.group(2).strip()
        # Skip header rows
        if re.match(r"^(?:Description|Sum\s+Insured|Total|Grand|Base|Additional|Loading)", desc, re.I):
            continue
        if desc and amt:
            regex_rows.append({"description": desc, "amount": amt})

    # Pattern: Commercial Package / structured summary table — single-space
    # separator between description and amount.
    # Matches lines like "Fire and Allied Perils-Bharat Laghu Udyam Suraksha 8,00,00,000.00"
    # We constrain to known cover names so we don't accidentally pick up arbitrary lines.
    _COVER_LABEL_KEYWORDS = (
        r"Fire(?:\s+and\s+Allied\s+Perils)?(?:[A-Za-z\s\-]*)?",
        r"Burglary(?:\s+and\s+Robbery)?(?:\s+Cover)?",
        r"Public\s+Liability(?:\s+Cover)?",
        r"Business\s+Interruption(?:\s+Cover)?",
        r"Machinery\s+Breakdown(?:\s+Cover)?",
        r"Money\s+Insurance(?:\s+Cover)?",
        r"Plate\s+Glass(?:\s+Cover)?",
        r"Neon\s+Sign(?:\s+Cover)?",
        r"Electronic\s+Equipment(?:s)?(?:\s+Insurance)?(?:\s+Cover)?",
        r"Fidelity\s+Guarantee(?:\s+Cover)?",
        r"Group\s+Personal\s+Accident(?:\s+Cover)?",
        r"Workmen.?s?\s+Compensation(?:\s+Cover)?",
        r"Portable\s+Equipment(?:s)?(?:\s+Cover)?",
        r"Baggage(?:\s+Insurance)?(?:\s+Cover)?",
        r"Pedal\s+Cycle(?:\s+Cover)?",
        r"Material\s+Damage(?:\s+Cover)?",
        r"Loss\s+of\s+Profit(?:\s+Cover)?",
        r"Industrial\s+All\s+Risk(?:s)?",
        r"Standard\s+Fire(?:\s+and\s+Special\s+Perils)?(?:\s+Cover)?",
        r"Marine(?:\s+Cargo)?(?:\s+Cover)?",
        r"Cyber(?:\s+Liability)?(?:\s+Cover)?",
        r"Earthquake(?:\s+Cover)?",
        r"Terrorism(?:\s+Damage)?(?:\s+Cover)?",
        r"Erection\s+All\s+Risk(?:s)?",
        r"Contractor.?s?\s+All\s+Risk(?:s)?",
    )
    _cover_pat = r"(" + r"|".join(_COVER_LABEL_KEYWORDS) + r"(?:[^\n]{0,80})?)"
    for rm in re.finditer(
        _cover_pat + r"\s+(\d{1,3}(?:,\d{2,3})+\.\d{2})\s*(?:\n|$)",
        policy_text, re.I,
    ):
        desc = rm.group(1).strip(" .,-:")
        amt = rm.group(2).strip()
        if desc and amt:
            regex_rows.append({"description": desc, "amount": amt})

    # Find richest SI context across the entire policy text
    schedule_sections = []
    # Pattern 1: Policy schedule summary table
    m1 = re.search(
        r"(?:Description\s+Sum\s+(?:Insured|to\s+be\s+Insured)|POLICY\s+SCHEDULE)"
        r"[\s\S]{0,200}?([\s\S]{50,3000}?)"
        r"(?:Additional.*Loading|Base\s*Premium|Special\s*Discount|\Z)",
        policy_text, re.I)
    if m1:
        schedule_sections.append(m1.group(0))
    # Pattern 2: Per-section SI tables
    for m2 in re.finditer(
        r"SECTION\s+\d+[^\n]{0,60}\n([\s\S]{30,1000}?)(?=SECTION\s+\d+|\Z)",
        policy_text, re.I):
        schedule_sections.append(m2.group(0))
    
    # P0-B (2026-09-06): this used to be `[:18000]` — a policy schedule
    # longer than that lost every row past the cap, with nothing to say so.
    # The context is now read in WINDOWS and each window is asked
    # separately; the rows merge and de-duplicate below exactly as the
    # regex rows already do.
    _ctx_full = ("\n\n---\n\n".join(schedule_sections)
                 if schedule_sections else policy_text)
    _SI_WIN = 18000
    _contexts = _window_text(_ctx_full, _SI_WIN)
    if len(_contexts) > 1:
        log.info("legacy SI fallback: %d chars of schedule read in %d "
                 "window(s)", len(_ctx_full), len(_contexts))

    prompt_tpl = """Extract ALL Sum Insured entries from this insurance policy document. Return JSON array only.

This works for ANY policy type — Fire, IAR, Industrial All Risks, Erection All Risks (EAR), Contractors All Risks (CAR), Marine, Burglary, Machinery Breakdown, Boiler Explosion, Electronic Equipment, Standard Fire & Special Perils (SFSP), etc.

Each item: {{"description": "exact section/peril label from document", "amount": "number like 1,54,00,00,000.00"}}

WHAT TO EXTRACT:
- Every Sum Insured entry for each section / peril / coverage / sub-coverage mentioned in the policy schedule
- Section-wise SI tables (e.g. Section I Material Damage = Rs. X, Section II BI = Rs. Y)
- Peril-wise SI (e.g. Fire SI, Earthquake SI, Terrorism SI, MB SI, BE SI, EE SI)
- Item-wise SI tables (e.g. Building = X, Plant & Machinery = Y, Stocks = Z, Furniture = W)
- Sub-limits and add-on cover sub-limits (e.g. Removal of Debris, Loss of Rent, Architects Fees)
- Location-wise SI (e.g. Location 1 = X, Location 2 = Y, Andhra Pradesh = Z)
- Co-insurance share amounts
- Bare "Sum Insured - X" or "Total Sum Insured: X" or "Project Sum Insured: X" declarations (use that exact phrase as description)
- Annual Gross Profit / FLOP SI / MLOP SI

ABSOLUTE EXCLUSIONS (NEVER extract these):
- Premium amounts (Net Premium, Gross Premium, Final Premium, etc.)
- GST / CGST / SGST / IGST amounts
- Stamp Duty amounts
- Loading amounts / Discount amounts / Rebate amounts
- Endorsement Premium amounts
- Service Tax amounts (legacy policies)
- Terrorism Premium (this is a premium, not SI — but "Terrorism Damage Cover SI" IS valid)
- Any percentage-only values ("10% of SI", "5% of claim", "Rs 50,000 or 5% whichever is higher")
- Excess / deductible amounts (those go elsewhere)
- Refund amounts
- Cheque numbers / receipt numbers / reference numbers / policy numbers / phone numbers
- Date values mistaken for amounts (e.g. "22012025" is a date, not SI)
- Tax registration numbers (GSTIN, PAN, CIN)
- Coverage limits expressed as multipliers without absolute values

STRICT RULES:
- Amount must be a real monetary value with >= 5 digits (10,000 or more)
- Description must come VERBATIM from the document
- No header rows (e.g. "Section / Peril Covered | Sum Insured (Rs.)")
- No "Grand Total" rows that just sum up other rows already extracted (UNLESS the policy has ONLY a single project-wide SI like in EAR/CAR — then include it as "Total Sum Insured" or "Project Sum Insured")
- Deduplicate identical description+amount pairs
- Preserve the original Indian-format number with commas (e.g. "1,54,81,60,000.00" not "15481600000")

Policy text:
{context}

JSON array:"""
    from backend.llm.router import call_with_completion

    # R-3: a schedule window that could not be completed contributed no rows,
    # and a short SI table reads exactly like a policy with few covers. The
    # unresolved windows are named for the surveyor; nothing is fabricated and
    # no partial row is accepted.
    _si_unresolved: List[str] = []

    def _extract_context(_ctx: str, _label: str, _depth: int = 0,
                         _budget: Optional[List[int]] = None
                         ) -> List[Dict[str, Any]]:
        if _budget is None:
            _budget = [_SI_RECOVERY_MAX_CALLS]
        if _budget[0] <= 0:
            log.warning("legacy SI window %s: recovery budget of %d call(s) "
                        "exhausted; this window stays INCOMPLETE and "
                        "contributes no rows", _label, _SI_RECOVERY_MAX_CALLS)
            _si_unresolved.append(_label)
            return []
        _budget[0] -= 1
        try:
            outcome = call_with_completion(
                router, "complete", prompt_tpl.replace("{context}", _ctx),
                task="deep", max_tokens=2000)
            rows, parse_complete = _json_array_rows_checked(outcome.text)
            if outcome.complete and parse_complete:
                return rows
            # M-2: decompose ONLY on provider truncation. That is a size
            # problem, and a smaller window produces an answer that fits.
            # A response the provider finished but the parser had to salvage
            # is MALFORMED output, not oversized input — re-asking for halves
            # of the same text does not make the model emit valid JSON, so it
            # would be pure spend. Either way the salvaged rows are
            # diagnostics and never become report data.
            if (not outcome.complete and _depth < _SI_RECOVERY_MAX_DEPTH
                    and len(_ctx) >= 3000):
                subs = _window_text(_ctx, max(1800, len(_ctx) // 2), overlap=300)
                if len(subs) > 1:
                    merged = []
                    for i, sub in enumerate(subs):
                        merged.extend(_extract_context(
                            sub, f"{_label}.{i + 1}", _depth + 1, _budget))
                    return merged
            log.warning("legacy SI window %s remains INCOMPLETE (%s); salvaged "
                        "rows will not become report data", _label,
                        "provider truncated" if not outcome.complete
                        else "parser could not read the answer in full")
            _si_unresolved.append(_label)
            return []
        except Exception as e:
            log.debug("AI SI extraction failed (window %s): %s", _label, e)
            return []

    for _wi, _ctx in enumerate(_contexts):
        try:
            for item in _extract_context(_ctx, str(_wi)):
                desc = str(item.get("description", "")).strip()
                amt = str(item.get("amount", "")).strip()
                if desc and amt and any(c.isdigit() for c in amt):
                    ai_rows.append({"description": desc, "amount": amt})
        except Exception as e:
            log.debug("AI SI extraction failed (window %s): %s", _wi, e)

    if _si_unresolved and notes is not None:
        notes.append(
            "SI_EXTRACTION_INCOMPLETE: %d schedule window(s) (%s) could not be "
            "read in full - Sum Insured rows printed there are NOT in this "
            "report" % (len(_si_unresolved), ", ".join(_si_unresolved)))

    # Merge regex_rows + ai_rows.
    seen = set()
    result = []
    def _norm_key(d, a):
        d_n = (d or "").strip().lower()
        a_n = re.sub(r'[^0-9]', '', (a or ""))
        return d_n + "|" + a_n

    for r in regex_rows:
        desc = r.get("description", "")
        amt = r.get("amount", "")
        # VALIDATE: only real amounts with meaningful descriptions
        if not _is_valid_si_amount(amt) or not _is_valid_si_description(desc):
            continue
        k = _norm_key(desc, amt)
        if k not in seen:
            seen.add(k)
            result.append({"description": desc, "amount": amt})

    for r in ai_rows:
        desc = r.get("description", "")
        amt = r.get("amount", "")
        # VALIDATE: only real amounts with meaningful descriptions
        if not _is_valid_si_amount(amt) or not _is_valid_si_description(desc):
            continue
        k = _norm_key(desc, amt)
        if k not in seen:
            seen.add(k)
            result.append({"description": desc, "amount": amt})

    # Prefer item-level SI over caps: if any 'Item SI' or 'First Loss' rows
    # are present, remove high-level 'per location' / 'limited to' cap rows.
    try:
        has_item_like = any(re.search(r"\b(item\s*si|first\s*loss|first\s*loss\s*si|item\b)",
                                      r.get("description",""), re.I)
                            for r in result)
        if has_item_like:
            filtered = [r for r in result if not re.search(r"\b(per\s*location|limited\s+to|per\s*location\s*si|cap\b)",
                                                           r.get("description",""), re.I)]
            if filtered:
                result = filtered
    except Exception:
        pass

    return result


def _ai_extract_key_fields(all_pages: List[tuple], fields: Dict, router) -> Dict[str, str]:
    """
    REGEX-ONLY key field extraction — NO LLM call.
    AI is reserved for Section 8 observations and Sum Insured rows only.
    """
    result: Dict[str, str] = {}
    full_text = "\n\n".join(t for _, _, t in all_pages)

    # insured_name_only
    if not fields.get("insured_name_only") and len(fields.get("insured", "").strip()) < 3:
        for pat in [
            r"(?:Name\s*of\s*the?\s*Insured|Insured(?:'s)?\s*Name)\s*[:\-\n]\s*([A-Z][A-Za-z\s\.\,\&Pvt\.Ltd]{5,80}(?:PVT\.?\s*LTD\.?|LIMITED|LLP|POWER|SOLAR|ENERGY))",
            r"(?:Proposer|Insured)\s*:\s*([A-Z][A-Za-z\s\.\,\&]{5,80}(?:PVT|LTD|LIMITED|POWER|SOLAR|ENERGY|WIND))",
        ]:
            m = re.search(pat, full_text, re.I)
            if m:
                name = m.group(1).strip()
                if name and len(name) >= 5:
                    result["insured_name_only"] = name
                    break

    # insured_address
    if not fields.get("insured_address"):
        for pat in [
            r"(?:Postal\s*Address|Registered\s*Address|Correspondence\s*Address)\s*[:\-\n]\s*([^\n]{10,200})",
            r"(?:Address\s*of\s*the?\s*Insured|Insured\s*Address)\s*[:\-\n]\s*([^\n]{10,200})",
        ]:
            m = re.search(pat, full_text, re.I)
            if m:
                addr = m.group(1).strip()
                addr = re.sub(r",\s*\n\s*", ", ", addr)
                addr = re.sub(r"\s{2,}", " ", addr).strip(" ,")
                if addr and len(addr) >= 10:
                    result["insured_address"] = addr
                    break

    # loss_location
    if not fields.get("loss_location") and not fields.get("location_of_loss"):
        for pat in [
            r"(?:Location\s*of\s*Loss|Site\s*of\s*Loss|Loss\s*(?:Site|Location|Address))\s*[:\-\n]\s*([^\n]{10,200})",
            r"(?:Risk\s*Location|Insured\s*Location|Situation\s*Address)\s*[:\-\n]\s*([^\n]{10,200})",
        ]:
            m = re.search(pat, full_text, re.I)
            if m:
                loc = m.group(1).strip()
                loc = re.sub(r",\s*\n\s*", ", ", loc)
                loc = re.sub(r"\s{2,}", " ", loc).strip(" ,")
                if loc and len(loc) >= 10:
                    result["loss_location"] = loc
                    break

    # place_held_at
    if not fields.get("place_held_at"):
        m = re.search(r"(?:Place\s*Held\s*At|Survey\s*(?:Venue|Location|Place))\s*[:\-\n]\s*([^\n]{5,150})", full_text, re.I)
        if m:
            result["place_held_at"] = m.group(1).strip()

    # wtg_location
    if not fields.get("wtg_location"):
        loc_m = re.search(
            r"Risk\s*location\s*address\s*[-:]\s*(?:WTG\s*Location\s*[Nn]o\.?\s*\w+,?\s*)?(Khasra[^\n]{5,200})",
            full_text, re.I)
        if not loc_m:
            loc_m = re.search(r"(?:Khasra\s*[Nn]o\.?|Survey\s*[Nn]o\.)\s*[\d\w\/]+[,\s]+(?:Village|V\.?P\.)\s*[^\n]{5,120}", full_text, re.I)
        if loc_m:
            loc = (loc_m.group(1) if loc_m.lastindex else loc_m.group(0)).strip()
            loc = re.sub(r",\s*\n\s*", ", ", loc)
            loc = re.sub(r"\s{2,}", " ", loc).strip(" ,")
            if loc and len(loc) >= 8:
                result["wtg_location"] = loc

    # affected_item_name
    if not fields.get("affected_item_name"):
        for pat in [
            r"(?:Item\s*(?:Affected|Damaged|Stolen)|Affected\s*Item|Damaged\s*Item)\s*[:\-\n]\s*([^\n]{3,80})",
            r"\b(Inverter[\s\-]*\d+|DC\s*[Cc]ables?(?:\s*[\d\.]+\s*[Kk][Mm])?|Solar\s*[Mm]odules?|Power\s*[Cc]ables?|Control\s*[Cc]ables?|Transformer)\b",
        ]:
            m = re.search(pat, full_text, re.I)
            if m:
                item = (m.group(1) if m.lastindex else m.group(0)).strip()
                if item and len(item) >= 3:
                    result["affected_item_name"] = item
                    break

    # affected_item_description
    if not fields.get("affected_item_description") and not fields.get("item_description"):
        m = re.search(r"(?:Description\s*of\s*(?:Item|Loss)|Item\s*Description)\s*[:\-\n]\s*([^\n]{5,150})", full_text, re.I)
        if m:
            result["affected_item_description"] = m.group(1).strip()

    return result


def _validate_date_of_appointment(fields: Dict[str, str]) -> Dict[str, str]:
    """Reject obviously-wrong date_of_appointment values.

    Three rules, all must pass:
      1. Appointment must be on or after the date of loss (delta >= -7 days
         allows for paperwork-dated-before-loss edge cases).
      2. Appointment must be within 90 days of loss (an ILA is "immediate" —
         a 3+ month gap typically means the LLM grabbed an unrelated date,
         e.g. project commissioning date 09/03/2018 in the JIR).
      3. If date_of_survey exists, appointment must be on or before survey
         (you can't survey before being appointed).

    Failed dates are removed and the original is preserved in
    `date_of_appointment_rejected` for audit. Empty value will then default
    to "Awaited" via the standard N/A fallback.
    """
    doa_raw = (fields.get("date_of_appointment") or "").strip()
    dol_raw = (fields.get("date_of_loss") or "").strip()
    dos_raw = (fields.get("date_of_survey") or "").strip()
    if not doa_raw:
        return fields

    def _parse(d: str):
        d = d.strip()
        from datetime import datetime as _dt
        for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d-%m-%y", "%d/%m/%y",
                    "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %B %Y",
                    "%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
            try:
                return _dt.strptime(d, fmt)
            except Exception:
                continue
        # Intervening-night format: "28-29/11/2025" → use the LATER day
        m = re.match(r"(\d{1,2})\s*[-–]\s*(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{2,4})", d)
        if m:
            day = m.group(2); mon = m.group(3); yr = m.group(4)
            if len(yr) == 2:
                yr = "20" + yr
            try:
                return _dt.strptime(f"{day}-{mon}-{yr}", "%d-%m-%Y")
            except Exception:
                pass
        return None

    doa_dt = _parse(doa_raw)
    dol_dt = _parse(dol_raw)
    dos_dt = _parse(dos_raw)
    if not doa_dt:
        return fields

    rejected_reason = None

    # Rule 1 + 2: vs date of loss
    if dol_dt:
        delta_days = (doa_dt - dol_dt).days
        if delta_days < -7:
            rejected_reason = f"appointment {delta_days} days before loss"
        elif delta_days > 90:
            rejected_reason = f"appointment {delta_days} days after loss (>90)"

    # Rule 3: must be on or before survey date
    if not rejected_reason and dos_dt and doa_dt > dos_dt:
        delta_days = (doa_dt - dos_dt).days
        rejected_reason = f"appointment {delta_days} days AFTER survey date"

    if rejected_reason:
        log.warning("date_of_appointment %r rejected: %s", doa_raw, rejected_reason)
        fields["date_of_appointment_rejected"] = doa_raw
        fields.pop("date_of_appointment", None)

    return fields


def _ai_policy_excess(fields: Dict[str, Any], all_pages) -> None:
    """Legacy AI extraction of ALL policy excess clauses (bullets).

    S-1/P-3 (2026-09-06): this used to run unconditionally inside
    `_post_process_fields`, i.e. BEFORE the repo policy pipeline, whose
    `_apply_policy_structure` then overwrote `policy_excess` with the
    authoritative structured value (legacy provenance is not in
    `repo_fill._PROTECTED`). Both ran and one was thrown away — a whole deep
    call per policy window of pure waste. It is now called only when the repo
    path is not going to supply the value, or afterwards when it did not.
    Behaviour of the block itself is unchanged.
    """
    _pe_current = (fields.get("policy_excess", "") or "").strip()
    _pe_is_single_clause = (
        _pe_current and
        "\n" not in _pe_current and
        "•" not in _pe_current and
        len(_pe_current) < 300
    )
    if _is_blankish(_pe_current) or _pe_is_single_clause:
        try:
            # ── Build policy text with LONGEST POLICY DOC FIRST (by page count) ──
            # When MULTIPLE policy docs exist, the master policy copy has the most
            # pages with the full schedule. Endorsements / RHL letters are usually
            # 1-3 pages of supplementary text.
            #
            # Primary sort: page count (descending) — longest policy wins.
            # Tiebreaker: char count (descending).
            # Only documents that LOOK like policy copies are included
            # (positive policy content signals, not just "not a JIR").
            from collections import defaultdict as _dd_exc
            _by_file_exc = _dd_exc(list)
            for fn, pg, tx in all_pages:
                _by_file_exc[fn].append((fn, pg, tx))

            _policy_candidates = []   # docs that pass strict policy filter
            _other_candidates = []    # ambiguous docs, used only if no policy found

            for fn, file_pages in _by_file_exc.items():
                doc_text = "\n".join(t for _, _, t in file_pages)
                doc_l = doc_text[:8000].lower()
                fn_l = fn.lower()
                page_count = len(file_pages)
                char_count = len(doc_text)

                # Reject obvious non-policy by content
                jir_hits = sum([
                    "joint inspection" in doc_l,
                    "date of survey" in doc_l,
                    "held in presence" in doc_l or "held in the presence" in doc_l,
                    "place held at" in doc_l,
                    "different than intended" in doc_l,
                ])
                intim_hits = sum([
                    "intimation" in doc_l,
                    "we hereby intimate" in doc_l,
                    "loss intimation" in doc_l,
                ])
                if jir_hits >= 2 or intim_hits >= 2:
                    continue
                if any(k in fn_l for k in ("jir", "joint", "intim", "mail", "email",
                                            "mom", "minute", "fir", "police", "estimate",
                                            "quotation", "invoice", "photo", "claim form")):
                    continue

                # Positive policy content signals
                policy_hits = sum([
                    "policy no" in doc_l or "policy number" in doc_l,
                    "sum insured" in doc_l,
                    "period of insurance" in doc_l or "policy period" in doc_l,
                    "excess" in doc_l and ("deductible" in doc_l or "claim amount" in doc_l),
                    "co-insurance" in doc_l,
                    "endorsement" in doc_l or "policy copy" in doc_l,
                    bool(re.search(r"\b(material damage|machinery breakdown|business interruption|erection all risk|industrial all risk|fire and special perils)\b", doc_l)),
                ])
                if policy_hits >= 2 or any(k in fn_l for k in ("policy", "schedule", "ear", "iar", "endorsement", "policy copy")):
                    _policy_candidates.append((fn, page_count, char_count, doc_text))
                else:
                    _other_candidates.append((fn, page_count, char_count, doc_text))

            # Sort: page count DESC, then char count DESC (tiebreaker)
            _policy_candidates.sort(key=lambda x: (x[1], x[2]), reverse=True)
            _other_candidates.sort(key=lambda x: (x[1], x[2]), reverse=True)

            # Prefer POLICY-classified docs; fall back to OTHER if none found
            chosen = _policy_candidates if _policy_candidates else _other_candidates

            if chosen:
                policy_pages_text_exc = "\n\n".join(c[3] for c in chosen)
            else:
                # Last-resort fallback: every page. `full_text` was a local of
                # _post_process_fields and did not come with this block when it
                # moved here, so reaching this branch raised NameError, the
                # outer except swallowed it, and the WHOLE policy-excess
                # extraction was silently skipped for any case where no
                # document passed the policy filter.
                policy_pages_text_exc = "\n".join(t for _, _, t in all_pages)

            if policy_pages_text_exc and len(policy_pages_text_exc) > 100:
                _exc_prompt_tpl = """Extract ONLY the actual excess/deductible/franchise/waiting-period clauses from this policy.

    RULES:
    - Return ONLY bullet points of ACTUAL excess clauses found in the policy
    - Each bullet: • <Peril/Section>: <exact clause wording with % and Rs amounts>
    - NEVER add notes, commentary, explanations about what you did NOT find
    - NEVER write "Note:", "The following were searched but not found", or similar
    - NEVER list clause types that don't exist in this policy
    - If the policy has only 1 excess clause, return only that 1 bullet
    - If the policy has 5 excess clauses, return all 5
    - Extract the EXACT wording from the policy — do not paraphrase
    - Include % AND minimum Rs amount for each clause
    - Do NOT include exclusion text, premium, GST, stamp duty

    Policy text:
    {POLICY_TEXT}

    Actual excess clauses found (bullets only, no commentary):"""
                # FIX v19: `router` is NOT a parameter of _post_process_fields.
                # Use lazy import of get_router() so the AI excess call actually runs.
                _exc_raw = ""
                try:
                    from backend.llm.router import (call_with_completion,
                                                    get_router as _get_router_exc)
                    _local_router_exc = _get_router_exc()
                    if _local_router_exc is not None:
                        # P0-B: windowed, so a clause past the old 18,000-char
                        # cap is still read. Bullets from each window are
                        # concatenated and de-duplicated below.
                        _exc_parts, _exc_seen = [], set()
                        _exc_wins = _window_text(policy_pages_text_exc, 18000)
                        if len(_exc_wins) > 1:
                            log.info("policy excess: %d chars read in %d window(s)",
                                     len(policy_pages_text_exc), len(_exc_wins))
                        _exc_missing = 0
                        for _ew in _exc_wins:
                            _out = call_with_completion(
                                _local_router_exc, "complete",
                                _exc_prompt_tpl.replace("{POLICY_TEXT}", _ew),
                                task="deep", max_tokens=3000)
                            _one = _out.text if _out.complete else ""
                            if not _out.complete:
                                _exc_missing += 1
                            for _ln in _one.splitlines():
                                _k = re.sub(r"\s+", " ", _ln.strip().lower())
                                if _k and _k in _exc_seen:
                                    continue
                                if _k:
                                    _exc_seen.add(_k)
                                _exc_parts.append(_ln)
                        _exc_raw = "\n".join(_exc_parts)
                        if _exc_missing:
                            # Say which part of the policy this list does
                            # not cover; a short list must never be able to
                            # imply a policy with few excess clauses.
                            _prev_cov = str(fields.get("_coverage_notes") or "").strip()
                            _note = ("POLICY_EXCESS_INCOMPLETE: %d of %d policy "
                                     "section(s) could not be read in full - the "
                                     "excess list below may be short"
                                     % (_exc_missing, len(_exc_wins)))
                            fields["_coverage_notes"] = (
                                (_prev_cov + "; " + _note) if _prev_cov else _note)
                except Exception as _exc_router_e:
                    log.warning("Policy excess AI router failed: %s", _exc_router_e)
                _exc_raw = _strip_md(_exc_raw).strip()
                # v23: Strip AI commentary — "Note:", "searched but not found", "The following"
                # Keep ONLY actual bullet points starting with • that contain real excess data
                _exc_lines = _exc_raw.split("\n")
                _exc_clean = []
                for _el in _exc_lines:
                    _el_s = _el.strip()
                    # Skip empty
                    if not _el_s: continue
                    # Skip commentary lines (Note:, searched for, not found, etc.)
                    if re.match(r"^(?:Note|NOTE|➤\s*Note|Based on|The (?:following|policy)|Only one|searched)", _el_s, re.I):
                        continue
                    if re.search(r"searched\s*for\s*but\s*not\s*found|not\s*(?:found|explicitly\s*stated|mentioned)", _el_s, re.I):
                        continue
                    if re.search(r"no\s*separate\s*excess|not\s*covered\s*with", _el_s, re.I):
                        continue
                    _exc_clean.append(_el)
                _exc_raw = "\n".join(_exc_clean).strip()
                # Accept only if AI returned real bullets with amounts
                _exc_bullets = [b for b in _exc_raw.split("\n") if b.strip().startswith("•")]
                if len(_exc_bullets) >= 2 and ("%" in _exc_raw or "Rs" in _exc_raw or "days" in _exc_raw.lower() or "INR" in _exc_raw):
                    fields["policy_excess"] = _exc_raw
                elif _exc_raw and len(_exc_raw) > 30 and _is_blankish(_pe_current):
                    fields["policy_excess"] = _exc_raw
        except Exception as _exc_outer_e:
            log.warning("Policy excess block failed: %s", _exc_outer_e)


def _derive_deductible_excess(fields: Dict[str, Any]) -> None:
    """Pick the excess clause that applies to THIS claim out of `policy_excess`.

    Split out with `_ai_policy_excess` so the deferred fallback path derives
    the deductible from the same value, in the same way, as the inline path.
    """
    # Deductible Excess: should contain ONLY the excess that is ACTUALLY APPLICABLE to this claim
    # (not all excess clauses from policy — those go in policy_excess)
    if _is_blankish(fields.get("deductible_excess")) and not _is_blankish(fields.get("policy_excess")):
        # If we have multiple excess clauses, try to determine which one applies
        pe_val = fields.get("policy_excess", "")
        cause = fields.get("cause_of_loss_short", "") or fields.get("cause_of_loss_brief", "") or ""
        pol_type = fields.get("type_of_policy", "")
    
        # If policy_excess has multiple bullets, pick the most relevant one
        if "•" in pe_val or "➤" in pe_val:
            bullets = [b.strip().lstrip("•➤ ").strip() for b in re.split(r"[•➤]", pe_val) if b.strip()]
            if bullets:
                # Try to find the bullet that matches the cause/type of loss
                applicable = None
                for b in bullets:
                    b_lower = b.lower()
                    # Match by cause keywords
                    if cause and any(kw in b_lower for kw in cause.lower().split()[:3]):
                        applicable = b
                        break
                    # Match by common keywords
                    if re.search(r"material\s*damage|all\s*claims?|each\s*and\s*every|per\s*claim", b_lower):
                        applicable = b
                        break
                if not applicable:
                    applicable = bullets[0]  # Default to first excess clause
                fields["deductible_excess"] = applicable
        else:
            # Single excess clause — use as-is for deductible
            fields["deductible_excess"] = pe_val


def _post_process_fields(fields, all_pages, _api_fields=None,
                         defer_policy_excess: bool = False, kinds: Optional[Dict[str, str]] = None):
    """Fix extraction errors globally: insurer dedup, correct addresses, FLOP/MLOP, OCR garbage."""
    if _api_fields is None:
        _api_fields = {}
    full_text = "\n".join(t for _, _, t in all_pages)

    # ── PRE-PROCESSING: Rejoin hyphenated words split across lines ──────────
    # OCR often breaks words like "loca-\ntion" into two lines. This causes
    # regex patterns to miss the full text (e.g. "Per loca-" is captured but
    # "tion SI limited to 200 cr" on the next line is lost).
    # We create a "healed" version of full_text for excess/clause extraction.
    healed_text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", full_text)
    # Also rejoin lines that end with a comma (continuation)
    healed_text = re.sub(r",\s*\n\s*", ", ", healed_text)

    # Remove OCR garbage prefix from numeric values (■ or lone I before digits)
    for k, v in list(fields.items()):
        if v:
            c = re.sub(r"^[■□▪I]\s*(?=\d)", "", str(v)).strip()
            if c != v: fields[k] = c

    # FIX insured: clear if value is a number (extraction error)
    iv = fields.get("insured", "")
    if iv and re.search(r"^\s*[\d,]+\.\d{2}\s*$", iv.split("\n")[0].strip()):
        del fields["insured"]

    # FIX insured: clear if value contains table header labels (e.g. "Insured Address\nPeriod Of Insurance")
    iv = fields.get("insured", "")
    if iv:
        first_line = iv.split("\n")[0].strip()
        junk_patterns = [
            r"^Insured\s+Address$",
            r"^Period\s+Of\s+Insurance",
            r"^Policy\s+(?:Number|No|Schedule|Period)",
            r"^Insurance\s+Company",
            r"^Coverage\s+Details",
            r"^Sum\s+Insured",
        ]
        if any(re.search(p, first_line, re.I) for p in junk_patterns):
            fields.pop("insured", None)

    # FIX insured: rebuild name + address from any document generically
    # BUT only if API didn't already provide a good value
    _api_has_insured = bool(_api_fields.get("insured", ""))
    if not _api_has_insured and ("insured" not in fields or "\n" not in fields.get("insured", "")):
        # Generic: find company name near "Insured Name" / "Principal" / "Assured" / "Name of Policyholder" header
        nm = None
        for nm_pat in [
            # v4: Line-wrap handler — "ACME CHITTORGARH SOLAR ENERGY\nPRIVATE" (Bajaj IAR)
            r"(?:Insured\s*Name|Name\s*&?\s*Address\s+of\s+the\s+Insured|"
            r"Name\s*&?\s*Address\s+of\s+the\s+Principal|Name\s+of\s+Policyholder|"
            r"Insured/Assured|Assured\s+Name|Principal)\s*\n+\s*"
            r"([A-Z][A-Z &\.]{3,80}?)\s*\n\s*"
            r"(PRIVATE|LIMITED|PVT\.?\s*LTD\.?|LTD\.?|PRIVATE\s+LIMITED)\b",
            # Pattern 1: "Insured Name\n<COMPANY NAME with LTD/PVT inline>"
            r"(?:Insured\s*Name|Name\s*&?\s*Address\s+of\s+the\s+(?:Insured|Principal)|"
            r"Name\s+of\s+Policyholder|Insured/Assured|Assured\s+Name|Principal)\s*\n+\s*"
            r"([A-Z][A-Z &\.]{3,80}(?:PRIVATE\s+LIMITED|PVT\.?\s*LTD\.?|LIMITED|PRIVATE|PVT|LTD|ENERGY|SOLAR|POWER))",
            # Pattern 2: "Name of the Insured\n<NAME>"
            r"Name\s*of\s*(?:the\s*)?Insured\s*\n+\s*([A-Z][A-Z &\.]{3,80}"
            r"(?:PRIVATE\s+LIMITED|PVT\.?\s*LTD\.?))",
            # Pattern 3: Bajaj table with code number intermediary
            r"(?:Insured\s*Name)\s*\n+\s*(?:Insured\s*Address\s*\n+\s*)?"
            r"(?:\d+\s*\n+\s*)?"
            r"([A-Z][A-Z &\.]{3,80}(?:PRIVATE\s+LIMITED|PVT\.?\s*LTD\.?))",
            # Pattern 4: "To, <NAME>" / "Dear <NAME>," letter format (SBI EAR)
            r"To,\s*\n\s*([A-Z][A-Z &\.]{3,80}(?:PRIVATE\s+LIMITED|PVT\.?\s*LTD\.?|LIMITED|LTD\.?))",
            r"Dear\s+([A-Z][A-Z &\.]{3,80}(?:PRIVATE\s+LIMITED|PVT\.?\s*LTD\.?|LIMITED|LTD\.?)),",
        ]:
            nm = re.search(nm_pat, full_text, re.I)
            if nm:
                # If this is the line-wrap pattern, combine the 2 groups
                if nm.lastindex == 2:
                    candidate = f"{nm.group(1).strip()} {nm.group(2).strip()}"
                else:
                    candidate = nm.group(1).strip()
                # Normalize whitespace
                candidate = re.sub(r"\s+", " ", candidate).strip()
                # Reject if candidate is a table label
                if re.search(r"^(?:Insured|Period|Policy|Insurance|Address|Sum|Coverage)\s", candidate, re.I):
                    nm = None
                    continue
                # Synthesize a single-group match-like object
                class _M:
                    def __init__(self, val): self._val = val
                    def group(self, _): return self._val
                nm = _M(candidate)
                break
        if not nm:
            # Fallback: any company-name-like pattern in first 3000 chars
            nm = re.search(
                r"([A-Z][A-Z &\.]{3,60}(?:PRIVATE\s+LIMITED|PVT\.?\s*LTD\.?))",
                full_text[:3000])
        am = re.search(
            r"(?:KHASARA|PLOT\s*NO|VILLAGE|SURVEY\s*NO|S\.?NO\.?)"
            r".{0,300}?(\d{6})",
            full_text, re.DOTALL | re.I)
        if nm:
            name = _fix_spacing(nm.group(1).strip())
            existing = fields.get("insured", "")
            if not existing or "\n" not in existing:
                addr = ""
                # PREFER JIR's cleaner address if present (JIR has structured "Address" field)
                jir_addr = ""
                for fn, pn, tx in all_pages:
                    # Fire ILA: a survey record by its CONTENT (`kinds`), never its file name;
                    # every other family keeps its file-name keywords. (This fill runs only when
                    # the case record has no insured: its value is not the case record's and is
                    # not part of a saved narrative's source revision.)
                    if _legacy_kind(fn, ("jir", "joint", "inspection", "mom", "minutes"), kinds, _SURVEY_KINDS):
                        # Look for "Address\n...<pincode>" block
                        ja = re.search(
                            r"(?:^|\n)\s*Address\s*\n\s*([^\n]{10,300}?(?:-\s*\d{6}|\d{6}))",
                            tx, re.I)
                        if ja:
                            jir_addr = re.sub(r"\s+", " ", ja.group(1).strip())[:250]
                            break
                if jir_addr:
                    addr = jir_addr
                elif am:
                    addr = re.sub(r"\s*\n\s*", ", ", am.group(0)).strip()
                    addr = re.sub(r",\s*,", ",", addr)
                    # Strip standard junk patterns
                    addr = re.sub(r"PO\s*Area\s*[-:]?\s*\.?,?\s*,?", "", addr, flags=re.I)
                    addr = re.sub(r"(?:Customer|Contact)\s*(?:Details?|Person)?\s*[:\-]?\s*.*", "", addr, flags=re.I)
                    addr = re.sub(r"Mr\.?\s+[A-Z][a-z]+\s+[A-Z].*", "", addr, flags=re.I)
                    addr = re.sub(r"\d{10}", "", addr)  # phone numbers
                    # Strip Bajaj-style policy form noise: "Street/Locality/Landmark:", "State:", "City:", "Area:", "Pincode:"
                    addr = re.sub(r"(?:Street|Locality|Landmark|State|City|Area|Pincode)\s*[:\-/]?\s*", "", addr, flags=re.I)
                    # Strip stray slashes between words (from form layout)
                    addr = re.sub(r"\s*/\s*", " ", addr)
                    addr = re.sub(r",\s*,", ",", addr)
                    addr = re.sub(r"^\s*,\s*", "", addr)
                    addr = re.sub(r",\s*$", "", addr)
                    addr = re.sub(r"\s+", " ", addr).strip()[:250]
                combined = f"{name}\n{addr}" if addr else name
                fields["insured"] = _fmt_name(combined)

    # Final insured sanitizer: keep only company name + one postal address line
    iv = fields.get("insured", "")
    if iv:
        lines = [ln.strip() for ln in re.split(r"\r?\n", iv) if ln.strip()]
        if lines:
            name_ln = lines[0]
            kept_addr = ""
            for ln in lines[1:]:
                if re.search(r"name\s+of\s+the\s+insurer|insurer\b|policy\b|email\b|contact\b|mobile\b", ln, re.I):
                    continue
                if re.search(r"bajaj|hdfc|icici|new\s*india|oriental|national\s*insurance", ln, re.I):
                    continue
                cleaned = re.sub(r"\s+", " ", ln).strip(" ,")
                if cleaned:
                    kept_addr = cleaned
                    break
            fields["insured"] = _fmt_name(f"{name_ln}\n{kept_addr}" if kept_addr else name_ln)

    # ── FIX INSURER: Extract from policy document using co-insurance highest share ──
    # Policy pages are the authoritative source for insurer name + address.
    # NEW behavior (v18+): if API gave us an insurer NAME (single line, no \n),
    # we still extract the address from the policy doc and append it to that name.
    # If API gave us a full block (name + address with \n), we keep it as-is.
    api_insurer = _api_fields.get("insurer", "") if "_api_fields" in dir() else ""
    current_insurer = fields.get("insurer", "")
    # Detect: did we get only a name from the API (no newline = no address part)?
    _api_name_only = bool(current_insurer.strip()) and "\n" not in current_insurer.strip()
    _need_insurer_from_doc = not current_insurer or _api_name_only

    if _need_insurer_from_doc:
        # Restrict to policy-classified docs by content/filename
        policy_pages_text = "\n\n".join(
            t for fn, _, t in all_pages
            # File-name keywords, unchanged for every family: what this writes is an
            # INTERMEDIATE value -- the case record's insurer name with an address appended --
            # that is part of every saved narrative's source revision (the name's API
            # provenance), so re-selecting its pages would stale saved narratives. It decides
            # nothing a Fire ILA prints: party_resolver's Fire mode prints only an address
            # the documents' own content supports (labelled offices, by authority), never
            # this file-name-selected one.
            if any(k in fn.lower() for k in ("policy", "schedule", "proposal", "erection_all", "ear"))
        )
        if not policy_pages_text:
            policy_pages_text = full_text

        # ── v23-FINAL-v4: 5-STRATEGY INSURER EXTRACTOR ──
        # Handles ALL Indian insurance policy formats (Bajaj, SBI, ICICI, HDFC, Tata, etc.)
        # Each strategy returns (name, address). First match wins.
        # Every address result is passed through _strict_addr_clean to remove garbage.
        extracted_name = ""
        extracted_addr = ""

        _name_pat = re.compile(
            r"\b([A-Z][A-Za-z\s&\.]{2,60}?(?:General\s+)?Insurance(?:\s+Company)?\s+(?:Limited|Ltd\.?))",
            re.I)

        # STRATEGY 1: "Registered and Head Office:" / "Regd. Office:" / "Corporate Office:"
        # IRDAI-mandated letterhead format (Bajaj Burglary, SBI EAR)
        s1 = re.search(
            r"(?:Registered\s+(?:and\s+Head\s+)?Office|Regd\.?\s+Office|"
            r"Corporate\s*&?\s*Registered\s+Office|Head\s+Office|Corporate\s+Office)"
            r"\s*[:\-]?\s*([^\n]{15,400})",
            policy_pages_text, re.I)
        if s1:
            _addr = _strict_addr_clean(s1.group(1))
            if _addr and len(_addr) > 15:
                extracted_addr = _addr
                _nm = _name_pat.search(policy_pages_text[:2500])
                if _nm:
                    extracted_name = _nm.group(1).strip()

        # STRATEGY 2: "Policy issuing office and Correspondence address" block (Bajaj IAR)
        if not extracted_addr:
            s2 = re.search(
                r"Policy\s+issuing\s+office\s+and\s+Correspondence\s+address[^\n]*\n"
                r"(?:[^\n]*\n)?"
                r"((?:[A-Z][A-Za-z\s&\.]+(?:Limited|Ltd))[^\n]{0,400}"
                r"(?:\n[^\n]{5,200}){0,4})",
                full_text, re.I)
            if s2:
                _block = s2.group(1)
                _nm_m = _name_pat.search(_block[:300])
                if _nm_m:
                    extracted_name = _nm_m.group(1).strip()
                    _after = _block[_nm_m.end():]
                    _after = re.sub(r"\s*\n\s*", " ", _after)
                    _addr = _strict_addr_clean(_after)
                    if _addr and len(_addr) > 15:
                        extracted_addr = _addr

        # STRATEGY 3: "Correspondence address" / "Servicing Branch Office" generic
        if not extracted_addr:
            s3 = re.search(
                r"(?:Correspondence\s+address|Servicing\s+Branch\s+Office|"
                r"Branch\s+Office\s+Address|Issuing\s+Office)[^\n]*[:\-]?\s*\n?\s*"
                r"((?:[A-Z][A-Za-z\s&\.]+(?:Limited|Ltd))?[^\n]{15,400})",
                full_text, re.I)
            if s3:
                _block = s3.group(1)
                _nm_m = _name_pat.search(_block[:300])
                if _nm_m:
                    if not extracted_name:
                        extracted_name = _nm_m.group(1).strip()
                    _after = _block[_nm_m.end():]
                    _addr = _strict_addr_clean(_after)
                else:
                    _addr = _strict_addr_clean(_block)
                if _addr and len(_addr) > 15:
                    extracted_addr = _addr

        # STRATEGY 4: Letterhead — find name + line with pincode in first 1500 chars
        if not extracted_addr:
            _first = full_text[:1500]
            _nm_m = _name_pat.search(_first)
            if _nm_m:
                if not extracted_name:
                    extracted_name = _nm_m.group(1).strip()
                _after_name = full_text[_nm_m.end():_nm_m.end() + 1500]
                _addr_m = re.search(r"([A-Z][^\n]{15,300}\d{6}(?:\s*\([A-Za-z]+\))?)", _after_name)
                if _addr_m:
                    _addr = _strict_addr_clean(_addr_m.group(1))
                    if _addr and len(_addr) > 15:
                        extracted_addr = _addr

        # STRATEGY 5: Co-insurance highest share (for multi-insurer policies)
        if not extracted_addr:
            co_insurer = _extract_co_insurer_highest_share(policy_pages_text)
            if co_insurer:
                if "\n" in co_insurer:
                    _nm, _, _addr = co_insurer.partition("\n")
                    extracted_name = re.sub(r"^M/s\.?\s+", "", _nm).strip()
                    extracted_addr = _strict_addr_clean(_addr)
                else:
                    extracted_name = re.sub(r"^M/s\.?\s+", "", co_insurer).strip()

        # Build final block
        if extracted_addr and extracted_name:
            extracted_insurer = f"M/s. {extracted_name}\n{extracted_addr}"
        elif extracted_name:
            extracted_insurer = f"M/s. {extracted_name}"
        else:
            extracted_insurer = ""

        # ── DECISION LOGIC ──
        if extracted_insurer and len(extracted_insurer.strip()) > 5:
            if _api_name_only:
                api_name = current_insurer.strip()
                if extracted_addr:
                    if not re.match(r"^M/s\.?", api_name, re.I):
                        api_name = "M/s. " + api_name
                    fields["insurer"] = f"{api_name}\n{extracted_addr}"
                    log.info("Insurer: API name + doc address: %s", api_name[:60])
                else:
                    if not re.match(r"^M/s\.?", api_name, re.I):
                        fields["insurer"] = "M/s. " + api_name
            else:
                fields["insurer"] = extracted_insurer
                log.info("Insurer from policy: %s", extracted_insurer.split('\n')[0][:60])

    # Final cleanup
    insurer_val = fields.get("insurer", "")
    if insurer_val:
        insurer_val = re.sub(
            r"((?:Bajaj|HDFC|ICICI|New India|Oriental|National|United|SBI|Tata|IFFCO|Reliance)"
            r"\s+\S+\s+Insurance(?:\s+Company)?\s+Limited)\s*\1",
            r"\1", insurer_val, flags=re.I)
        insurer_val = re.sub(r"^(?:M/s\.?\s+){2,}", "M/s. ", insurer_val, flags=re.I)
        if not re.match(r"^M/s\.?", insurer_val, re.I):
            insurer_val = "M/s. " + insurer_val
        fields["insurer"] = _fmt_name(insurer_val)

    # v23-final: REMOVED hardcoded insurer_overrides call.
    # User requires NO hardcoded addresses. Insurer name+address come strictly from:
    # (1) API insAdd field, (2) policy document via multi-strategy regex extractor.

    # FIX policy period: single clean pass (v23: removed duplicate)
    pp = fields.get("policy_period", "")
    if pp:
        pp = re.sub(r"Mid-\s*\n?\s*night", "Midnight", pp, flags=re.I)
        pp = re.sub(r"Mid-\s*$", "Midnight", pp, flags=re.I)
        pp = re.sub(r"\s+", " ", pp).strip()
        pp = re.sub(r"\b(?:00:00:00|00:00|00:01)\b\s*", "", pp).strip()
        pp = re.sub(r"^From\s+", "", pp, flags=re.I).strip()
        if pp and not re.match(r"^From\s+", pp, re.I):
            pp = "From " + pp
        pp = re.sub(r"^From\s+From\s+", "From ", pp, flags=re.I)
        fields["policy_period"] = pp

    # If policy_period is still blank, try to extract from Bajaj-style table format
    if _is_blankish(fields.get("policy_period")):
        pp_m = re.search(
            r"(\d{1,2}/\d{1,2}/\d{4})\s*\n\s*(\d{1,2}/\d{1,2}/\d{4})\s*\n\s*(\d{2}:\d{2})",
            full_text)
        if pp_m:
            from_date = pp_m.group(1)
            to_date = pp_m.group(2)
            time_str = pp_m.group(3)
            # Check if time is meaningful (not 00:00) — include if so
            if time_str != "00:00":
                fields["policy_period"] = f"From {time_str} {from_date} To {to_date} Midnight"
            else:
                fields["policy_period"] = f"From {from_date} To {to_date} Midnight"
        else:
            pp_m2 = re.search(
                r"Period\s*(?:of|Of)\s*Insurance[\s\S]{0,200}?"
                r"(\d{1,2}/\d{1,2}/\d{4})[\s\S]{0,100}?"
                r"(\d{1,2}/\d{1,2}/\d{4})",
                full_text, re.I)
            if pp_m2:
                fields["policy_period"] = f"From {pp_m2.group(1)} To {pp_m2.group(2)} Midnight"
            else:
                pp_m3 = re.search(
                    r"(?:Policy\s*period|Period\s*of\s*Insurance)\s*\n?\s*"
                    r"(\d{1,2}[-/][A-Z]{3}[-/]\d{2,4}\s+To\s+\d{1,2}[-/][A-Z]{3}[-/]\d{2,4})",
                    full_text, re.I)
                if pp_m3:
                    val = pp_m3.group(1).strip()
                    if not re.match(r"^From\s+", val, re.I):
                        val = "From " + val
                    fields["policy_period"] = val

    # FIX policy/deductible excess: reject exclusion text and normalize from policy clause.
    # Use healed_text to avoid multi-line truncation ("Per loca-\ntion" → "Per location")
    extracted_excess = _extract_excess_clause(healed_text)
    for pe_key in ("policy_excess", "deductible_excess"):
        pe = fields.get(pe_key, "")
        if not pe:
            continue
        pe = re.sub(r"(\w)-\s*$", lambda m: m.group(1), pe)
        pe = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", pe)
        pe = re.sub(r"minim-$", "minimum", pe, flags=re.I)
        pe = re.sub(r"\s+", " ", pe).strip(" ,")
        # Strip trailing numbered clause bleeds like "2. Warranted...", "2. As per..."
        pe = re.sub(r"\s+\d+\.\s+(?:Warranted|Other|Provided|Subject|As\s*per|any).*$", "", pe, flags=re.I | re.DOTALL).strip(" ,")
        # Strip trailing orphan number like "...claim. 2." or "...claim. 2" at end of string
        pe = re.sub(r"\s*\d+\.?\s*$", "", pe).strip(" ,")
        if pe and (pe.endswith("-") or len(pe) < 30 or not re.search(r"\d", pe)):
            escaped = re.escape(pe[:20])
            ext_m = re.search(escaped + r"[^\n]{0,200}", healed_text, re.I)
            if ext_m:
                extended = ext_m.group(0).strip()
                # Also strip trailing clause from extended version
                extended = re.sub(r"\s+\d+\.\s+(?:Warranted|Other|Provided|Subject|As\s*per).*$", "", extended, flags=re.I | re.DOTALL).strip(" ,")
                if len(extended) > len(pe):
                    pe = extended
        if _looks_like_excess_clause(pe):
            fields[pe_key] = pe
        else:
            fields.pop(pe_key, None)

    if extracted_excess:
        # Heal the extracted excess too
        extracted_excess = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", extracted_excess)
        extracted_excess = re.sub(r",\s*\n\s*", ", ", extracted_excess).strip()
        if _is_blankish(fields.get("policy_excess")):
            fields["policy_excess"] = extracted_excess

    # AI extraction of ALL policy excess clauses as bullet points for Section 1
    # ALWAYS run this — regex above only catches first clause, AI gets them ALL
    # Skip only if user has already manually set a multi-line bullet-point value
    if not defer_policy_excess:
        _ai_policy_excess(fields, all_pages)

    _derive_deductible_excess(fields)

    # FIX WTG risk location — extract from policy "Comments" field which has the actual address
    # Policy: "Risk location address - WTG Location no AK52, Khasra no 656/P, V/P Jooha..."
    if _is_blankish(fields.get("wtg_location")):
        wtg_addr_m = re.search(
            r"Risk\s*location\s*address\s*[-:]\s*(?:WTG\s*Location\s*[Nn]o\.?\s*\w+,?\s*)?"
            r"((?:Khasra|Village|V/P|Tehsil|Tal|District|Dist)[^\n,]{3,200}?(?:\d{6}|\w+,\s*\w+)\s*)",
            full_text, re.I)
        if wtg_addr_m:
            fields["wtg_location"] = re.sub(r"\s+", " ", wtg_addr_m.group(1)).strip(" ,")

    # FIX insured address for cases where policy has form-split address
    # Bajaj CPP policy splits address across form fields: we need to reconstruct
    if "insured" in fields:
        insured_v = fields["insured"]
        # If address line has "PO Area - -" artifacts from form fields, that's expected
        # but clean up double commas and trailing dashes
        insured_v = re.sub(r",\s*,+", ",", insured_v)
        insured_v = re.sub(r"PO\s*Area\s*[-:]\s*[-,\s]+", "", insured_v)
        insured_v = re.sub(r"\s{2,}", " ", insured_v).strip(" ,")
        fields["insured"] = insured_v

    # ── FIX DATE OF LOSS: strip "As per insured" prefix, capture all dates ──
    dol = fields.get("date_of_loss", "")
    if dol:
        # Remove "As per insured" / "As per JIR" / "As per" prefix
        dol = re.sub(r"(?:As\s*per\s*(?:insured|JIR|MOM|intimation)[,\s]*)", "", dol, flags=re.I)
        dol = re.sub(r"(?:many\s*dates?\s*)", "", dol, flags=re.I)
        dol = dol.strip(" ,\n()")
        fields["date_of_loss"] = dol

    # If date_of_loss is blank or too short, try to read multi-line dates from all_pages
    if _is_blankish(fields.get("date_of_loss")):
        for fn, pn, tx in all_pages:
            m = re.search(
                r"Date\s*of\s*Loss\s*[:\-]?\s*\n?"
                r"((?:.*\d{1,2}[\s,]+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|"
                r"January|February|March|April|June|July|August|September|October|November|December)"
                r"[\s,]+\d{4}.*\n?){1,3})",
                tx, re.I)
            if m:
                dates_raw = m.group(1).strip()
                # Clean "As per insured" prefix
                dates_raw = re.sub(r"(?:As\s*per\s*(?:insured|JIR|MOM)[,\s]*)", "", dates_raw, flags=re.I)
                dates_raw = re.sub(r"\s{2,}", " ", dates_raw).strip()
                if dates_raw and len(dates_raw) > 5:
                    fields["date_of_loss"] = dates_raw
                    break
    # FIX project capacity: append MW if just a number
    cap = fields.get("solar_project_capacity", "")
    if cap and re.match(r"^\d+$", cap.strip()):
        fields["solar_project_capacity"] = cap.strip() + " MW"

    # FIX insured business: always use full description from policy/JIR
    # Policy has "Business of the Insured\n<value>" or "Nature of Trade or Business: <value>"
    for biz_key in ("solar_insured_business", "wtg_insured_business", "insured_business"):
        biz = fields.get(biz_key, "")
        if biz and biz.strip().lower() in ("electric generation", "electric", "generation", "solar", "n/a", "na"):
            # This is a partial extraction — try to get full value
            # Source 1: Policy "Business of the Insured" label
            bm = re.search(r"(?:Business\s*of\s*the\s*Insured|Nature\s*of\s*(?:Trade|Business))"
                           r"\s*[:\-]?\s*\n?\s*([^\n]{5,120})", full_text, re.I)
            if bm:
                full_biz = bm.group(1).strip()
                # Clean prefix artifacts like "or Business: "
                full_biz = re.sub(r"^(?:or\s+)?(?:Trade|Business)\s*[:\-]\s*", "", full_biz, flags=re.I).strip()
                if full_biz.lower() not in ("na", "n/a", "none") and len(full_biz) > len(biz):
                    fields[biz_key] = full_biz

    # ── FIX APPOINTED BY: extract from intimation mail "From:" field ──────────
    # Rule: ONLY extract if API didn't provide appointed_by (intematePerson).
    # If API already has it, keep the API value.
    _api_appt = _api_fields.get("appointed_by", "") if "_api_fields" in dir() else ""
    _current_appt = fields.get("appointed_by", "")
    _need_appt_from_doc = not _current_appt or len(_current_appt.strip()) < 5

    if _need_appt_from_doc:
        intimation_pages_text = "\n\n".join(
            t for fn, _, t in all_pages
            if _legacy_kind(fn, ("intim", "mail", "email", "appoint"), kinds, _MAIL_KINDS)
        )
        if intimation_pages_text:
            # Find "From: Name <email@insurer.com>" pattern — the insurer's email to AKG
            # Look for From: with insurer domain (not AKG's own domain)
            from_blocks = re.findall(
                r"From\s*:\s*([^\n<]{3,80}?)\s*<([^>]+@(?!akgsurveyor)[^>]+)>",
                intimation_pages_text, re.I)
            
            appointed_name = ""
            appointed_email = ""
            appointed_desig = ""
            
            for raw_name, email in from_blocks:
                # Skip AKG's own forwarded mails
                if "akgsurveyor" in email.lower() or "govil" in raw_name.lower():
                    continue
                raw_name = raw_name.strip().strip('"\'')
                # Clean up: remove department suffixes like "/Claims"
                raw_name = re.split(r"[/\\|]", raw_name)[0].strip()
                # Remove domain-like fragments
                raw_name = re.sub(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", "", raw_name).strip()
                raw_name = re.sub(r"\s{2,}", " ", raw_name).strip()
                if len(raw_name.split()) >= 2 and len(raw_name) > 4:
                    appointed_name = raw_name
                    appointed_email = email.strip().lower()
                    break
            
            if appointed_name:
                # Look for designation in email signature (same document)
                # Search for name in signature block and extract designation
                sig_search = re.search(
                    rf"{re.escape(appointed_name.split()[0])}[^\n]{{0,60}}\n"
                    r"([^\n]{5,80}(?:Manager|Officer|Executive|Director|Head|Senior|Deputy|VP|President|Claims|Underwriter)[^\n]{0,60})",
                    intimation_pages_text, re.I)
                if not sig_search:
                    # Try to find designation near name anywhere in doc
                    sig_search = re.search(
                        r"(?:Senior|Deputy|Vice|Manager|Officer|Executive|Director|Head)\s*[-–—]?\s*"
                        r"(?:Manager|Officer|Claims|Commercial|Engineering|Non[- ]Motor|Technical)[^\n]{0,60}",
                        intimation_pages_text, re.I)
                if sig_search:
                    appointed_desig = sig_search.group(0).strip() if not sig_search.lastindex else sig_search.group(1).strip()
                    # Clean up designation
                    appointed_desig = re.sub(r"^[^A-Za-z]+", "", appointed_desig).strip()
                    appointed_desig = re.sub(r"\s{2,}", " ", appointed_desig)[:80]
                
                # Format: "Mr. Name (Designation)\nEmail: email"
                prefix = "" if re.match(r"^(?:Mr|Ms|Mrs|Dr)\.?\s", appointed_name, re.I) else "Mr. "
                line1 = f"{prefix}{appointed_name}"
                if appointed_desig:
                    line1 += f" ({appointed_desig})"
                fields["appointed_by"] = f"{line1}\nEmail: {appointed_email}"
                # prov tracking done in caller (precompute_report_assets)

    # FIX affected_item_name: reject junk values from policy boilerplate
    ai_val = fields.get("affected_item_name", "")
    if ai_val:
        JUNK_ITEM_PATTERNS = [
            r"under\s+the\s+policy",
            r"in\s+respect\s+of",
            r"pursuant\s+to",
            r"as\s+(?:per|described|mentioned)",
            r"forfeiture",
            r"premium",
            r"declaration",
            r"insurance\s+act",
            r"^solar\s*panel$",  # Too generic when JIR has specific item
            # v21: reject label-strings that the JIR layout puts on their own line
            r"^cause\s*of\s*loss\s*[:.\-]?\s*$",
            r"^items?\s*(?:stolen|damaged?|affected)\s*[:.\-/]?\s*$",
            r"^estimate\s*of\s*(?:material|machinery|bi)\b",
            r"^date\s*of\s*(?:loss|survey)\b",
            r"^location\s*of\s*loss\b",
            r"^description\s*[:.\-]?\s*$",
            r"^loss\s*description\s*[:.\-]?\s*$",
        ]
        if any(re.search(p, ai_val, re.I) for p in JUNK_ITEM_PATTERNS):
            fields.pop("affected_item_name", None)

    # FIX affected_item_name: extract from JIR if blank or junk
    # JUNK patterns: values that are actually label-strings from the JIR layout,
    # not real item names. The JIR puts "Cause of loss" on its own line followed
    # by the actual cause on the next line — our regex can accidentally capture
    # the label instead of the value. Reject these.
    _ITEM_LABEL_JUNK = re.compile(
        r"^(?:cause\s*of\s*loss|estimate\s*of\s*(?:material|machinery|bi)|"
        r"items?\s*(?:stolen|damaged?|affected)|"
        r"date\s*of\s*(?:loss|survey)|location\s*of\s*loss|"
        r"daily\s*generation|ppa\s*rate|description|loss\s*description|"
        r"sr\.?\s*no|signed\s*by|stamp\s*of)\s*[:.\-]?\s*$",
        re.I,
    )
    def _is_junk_item(v: str) -> bool:
        s = (v or "").strip(" .,:;-/\n")
        if not s or len(s) < 3:
            return True
        return bool(_ITEM_LABEL_JUNK.match(s))

    if _is_blankish(fields.get("affected_item_name")) or _is_junk_item(fields.get("affected_item_name", "")):
        # If junk made it in, clear it before fresh extraction
        if _is_junk_item(fields.get("affected_item_name", "")):
            fields.pop("affected_item_name", None)
        # Look in JIR for "Occurrence of loss" section content
        for fn, pn, tx in all_pages:
            if _legacy_kind(fn, ("jir", "joint", "inspection", "mom"), kinds, _SURVEY_KINDS):
                # Pattern: "Occurrence of loss / Statement of Eyewitness\nCABLE & CONNECTOR - 263 Nos"
                # The label may span multiple lines (e.g. "Occurrence of loss / Statement of\nEyewitness")
                # So we look for content AFTER the "Eyewitness" keyword
                occ_m = re.search(
                    r"(?:Occurrence\s*of\s*loss|Statement\s*of)"
                    r"[\s\S]{0,80}?(?:Eyewitness|witness)\s*\n\s*([A-Z][^\n]{5,120})",
                    tx, re.I)
                if not occ_m:
                    # Simpler: just "Occurrence of loss\n<content>" (no Eyewitness label)
                    occ_m = re.search(
                        r"Occurrence\s*of\s*loss\s*\n\s*([A-Z][^\n]{5,120})",
                        tx, re.I)
                if occ_m:
                    items_line = occ_m.group(1).strip()
                    # Extract main item before quantity indicators
                    item_clean = re.sub(r"\s*[-–]\s*\d+\s*(?:Nos|nos|mtr|KM|pcs|sets).*", "", items_line).strip()
                    if (item_clean and len(item_clean) >= 3
                        and not re.search(r"^As\s+per|^Statement", item_clean, re.I)
                        and not _is_junk_item(item_clean)):
                        fields["affected_item_name"] = item_clean
                        break
                # Pattern: "Items Stolen/Damage\nCable & accessories"
                items_m = re.search(r"Items?\s*(?:Stolen|Damage|Affected)\s*[:\-/]*\s*\n?\s*([^\n]{3,80})", tx, re.I)
                if items_m:
                    cand = items_m.group(1).strip().lstrip("/").strip()
                    if cand and not _is_junk_item(cand):
                        fields["affected_item_name"] = cand
                        break
        # Fallback: check intimation email (often has cleaner item descriptions)
        if _is_blankish(fields.get("affected_item_name")) or _is_junk_item(fields.get("affected_item_name", "")):
            for fn, pn, tx in all_pages:
                if _legacy_kind(fn, ("intim", "mail", "email"), kinds, _MAIL_KINDS):
                    items_m = re.search(r"Items?\s*(?:Stolen|Damage|Affected)\s*[:\-/]*\s*\n?\s*([^\n]{3,80})", tx, re.I)
                    if items_m:
                        cand = items_m.group(1).strip().lstrip("/").strip()
                        # Strip leading "/Damage" or "Damage" word patterns
                        cand = re.sub(r"^/?\s*Damage\s*[:\-]?\s*", "", cand, flags=re.I).strip()
                        if cand and not _is_junk_item(cand):
                            fields["affected_item_name"] = cand
                            break

    # Guardrail: never keep exclusion text in policy/deductible clauses.
    for pe_key in ("policy_excess", "deductible_excess"):
        pe = fields.get(pe_key, "")
        if pe and not _looks_like_excess_clause(pe):
            fields.pop(pe_key, None)

    # Ensure deductible mirrors policy excess when deductible is missing/invalid.
    if _is_blankish(fields.get("deductible_excess")) and not _is_blankish(fields.get("policy_excess")):
        fields["deductible_excess"] = fields.get("policy_excess", "")

    # FIX sum insured BI: extract FLOP/MLOP value from policy OCR text
    # Policy fuses: "Section2:FLOP/MLOP(IPperiod-12months)-EstimatedGrossprofit\n1,70,00,00,000.00"
    if not fields.get("sum_insured_bi_fire") or not fields.get("sum_insured_bi_mb"):
        fm = re.search(
            r"(?:FLOP|MLOP|Section\s*2|Business\s*Interruption"
            r"|Loss\s*of\s*Profit|Gross\s*[Pp]rofit)"
            r"[^\n]{0,200}\n\s*([\d,]{8,}\.\d{2})",
            full_text, re.I | re.DOTALL)
        if not fm:
            fm = re.search(r"FLOP.{0,120}?\n\s*([1-9][\d,]+\.\d{2})", full_text, re.I | re.DOTALL)
        if fm:
            v = _gc(fm.group(1)).strip()
            if not fields.get("sum_insured_bi_fire"): fields["sum_insured_bi_fire"] = v
            if not fields.get("sum_insured_bi_mb"):   fields["sum_insured_bi_mb"]   = v

    # FIX IAR MB sum insured: extract from "Machinery Breakdown Cover" clause.
    if not fields.get("sum_insured_md_mb"):
        mm = re.search(
            r"(?:Machinery\s*Breakdown\s*Cover|Plant\s*&\s*Machinery)"
            r"[^\n]{0,120}?(?:-|:|Rs\.?|INR)\s*([1-9][\d,]{5,}(?:\.\d{1,2})?)",
            full_text,
            re.I | re.DOTALL,
        )
        if mm:
            fields["sum_insured_md_mb"] = _gc(mm.group(1)).strip()

    # Propagate MD sum insured
    if "sum_insured_md_fire" not in fields and "sum_insured_table" in fields:
        fields["sum_insured_md_fire"] = fields["sum_insured_table"]

    return fields


# Cloud OCR returns markdown/HTML (Sarvam emits real <table> markup for the
# JIR grid), so a label and its value are separated by tags instead of ":".
# Every "label <sep> value" regex in this file was written for flat OCR text
# and silently stops matching. Flatten markup to plain "label: value" first.
_ROW_END_RE  = re.compile(r"</\s*tr\s*>", re.I)
_CELL_SEP_RE = re.compile(r"</\s*t[dh]\s*>\s*<\s*t[dh][^>]*>", re.I)
_BR_RE       = re.compile(r"<\s*br\s*/?\s*>", re.I)
_ANY_TAG_RE  = re.compile(r"<[^>]+>")
_MD_PIPE_RE  = re.compile(r"\s*\|\s*")


def _doc_kinds(pages) -> Dict[str, str]:
    """{file: what the document IS by its CONTENT} (doc_repo.classify_document: its own
    title / structure / content signals; the file name only breaks a tie). The ONE way a
    legacy page selector decides which document is a survey record, a mail or a policy --
    a file NAME ('JIR.pdf', 'policy mail.pdf') never decides it."""
    from backend.rag.doc_repo import classify_document
    by: Dict[str, List[str]] = {}
    for fn, _pn, tx in pages or []:
        by.setdefault(fn, []).append(str(tx or ""))
    return {fn: classify_document(" ".join(t), fn) for fn, t in by.items()}


_SURVEY_KINDS = ("JIR", "MOM")
_POLICY_KINDS = ("POLICY", "ENDORSEMENT")
_MAIL_KINDS = ("INTIMATION",)


def _legacy_kind(fn: str, kws: Sequence[str], kinds: Optional[Dict[str, str]],
                 want: Sequence[str]) -> bool:
    """A legacy page selector's test 'is this a <kind> document?'. The Fire ILA (`kinds`
    given: `_doc_kinds`) decides by the document's CONTENT; every other report family keeps
    its file-name keywords, unchanged. Not used by the two legacy PARTY fills (insured
    address, insurer address): they write an intermediate value into a case-record field
    the end-of-prefetch party resolver supersedes, and that field is hashed into every
    saved narrative's source revision -- re-selecting their pages would stale saved
    narratives (and print a letterhead's office as the case record's) for no printed gain."""
    if kinds is not None:
        return kinds.get(fn) in want
    return any(k in str(fn or "").lower() for k in kws)


def _flatten_markup(text: str) -> str:
    """Markdown/HTML table text -> flat 'label: value' lines.

    Every label regex in this file anchors on start-of-line, so table ROWS must
    become lines and CELL boundaries must become the label separator.
    """
    if not text or ("<" not in text and "|" not in text):
        return text
    t = _CELL_SEP_RE.sub(": ", text)   # cell boundary -> label separator
    t = _ROW_END_RE.sub("\n", t)       # row boundary  -> line break
    t = _BR_RE.sub(" ", t)
    t = _ANY_TAG_RE.sub(" ", t)
    t = _MD_PIPE_RE.sub(": ", t)       # markdown pipe tables
    # HTML entities of the OCR markup are characters, never text ('T&amp;D' is 'T&D')
    t = t.replace("&amp;", "&").replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">")
    t = re.sub(r"[ \t]+", " ", t)
    # a leading cell separator is not a label separator
    t = "\n".join(ln.strip().lstrip(":").strip() for ln in t.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", t)


def _doc_pages(session_id: str, selected_docs=None
               ) -> Dict[str, List[Tuple[str, int, str]]]:
    """{filename: [(fn, page, text), ...]} for this case, in page order.

    Built on `_get_all_pages`, which is memoised on the FILES (size + mtime),
    so this is a dictionary build over text the run already holds — not a
    second pass over the OCR cache. It also covers every allowed file type,
    where the readers that used to glob "*.pdf" could not see a JIR that was
    uploaded as an image, a DOCX or a spreadsheet.
    """
    out: Dict[str, List[Tuple[str, int, str]]] = {}
    try:
        for fn, pn, tx in _get_all_pages(session_id, selected_docs) or []:
            if tx and tx.strip():
                out.setdefault(fn, []).append((fn, pn, tx))
    except Exception as e:
        log.debug("document pages unavailable: %s", e)
        return {}
    for fn in out:
        out[fn].sort(key=lambda p: p[1])
    return out


def _doc_texts(session_id: str, selected_docs=None) -> Dict[str, str]:
    """{filename: whole document text}. Same source as `_doc_pages`."""
    return {fn: " ".join(t for _, _, t in fp)
            for fn, fp in _doc_pages(session_id, selected_docs).items()}


def _has_survey_document(session_id: str, selected_docs=None,
                         kinds: Optional[Dict[str, str]] = None) -> bool:
    """
    Return True if a JIR (Joint Inspection Report) or MOM (Minutes of Meeting)
    or any survey document was uploaded. Detects by:
    - Filename keywords: jir, joint, inspection, mom, minutes, meeting, survey
    - OCR content: Joint Inspection Report / Minutes of Meeting / Date of Survey patterns
    """
    # Text comes from _get_all_pages, which is memoised on the files themselves
    # and covers EVERY allowed file type. This used to glob "*.pdf" and re-read
    # and re-JSON-parse the whole OCR cache for every document - twice per
    # prefetch, for text the run already held - and a JIR uploaded as a JPG,
    # DOCX or XLSX was invisible to it, so the survey particulars it supports
    # were cleared as "no survey document".
    _docs = _doc_texts(session_id, selected_docs)
    if not _docs:
        return False
    # Keywords that identify JIR or MOM documents in filename
    survey_kws = {"jir", "joint", "inspection", "mom", "minutes", "meeting",
                  "survey_report", "joint_inspection", "joint-inspection"}
    for fn in _docs:
        if _legacy_kind(fn, tuple(survey_kws), kinds, _SURVEY_KINDS):
            return True
    # Also scan the document content for survey document markers
    try:
        for fn, _raw_text in _docs.items():
            pages_text = _flatten_markup(_raw_text)
            jir_score = 0
            if re.search(r"(?:date\s*of\s*survey|survey\s*date)\s*[:\-]?\s*\d", pages_text, re.I): jir_score += 2
            if re.search(r"(?:held\s*in\s*presence|place\s*held\s*at)\s*[:\-]", pages_text, re.I): jir_score += 2
            if re.search(r"(?:AKG\s*Ref|Joint\s*Inspection|Jain\s*Ref)\s*No", pages_text, re.I): jir_score += 2
            if re.search(r"minutes\s*of\s*meeting", pages_text, re.I): jir_score += 2
            if re.search(r"survey\s*particulars", pages_text, re.I): jir_score += 2
            # NEW: Catch AKG-style observation docs (e.g. 35MW_Selectable_OCR.pdf)
            if re.search(r"OBSERVATIONS?\s*(?:&|AND)\s*FINDINGS?", pages_text, re.I): jir_score += 3
            if re.search(r"ABOUT\s*SUBJECT\s*INCIDENT|SUBJECT\s*INCIDENT", pages_text, re.I): jir_score += 3
            if re.search(r"theft\s*incident|fire\s*incident|loss\s*incident", pages_text, re.I): jir_score += 2
            if re.search(r"we\s*visited|we\s*observed|during\s*(?:our\s*)?(?:visit|survey|inspection)", pages_text, re.I): jir_score += 2
            if jir_score >= 3:
                return True
    except Exception:
        pass
    return False


# Backward-compat alias
_has_jir_document = _has_survey_document


def _get_survey_pages(session_id: str, selected_docs=None,
                      kinds: Optional[Dict[str, str]] = None) -> list:
    """
    Return pages from JIR/MOM documents only.
    Used to extract survey-specific fields (date of survey, held in presence of,
    observations, cause of loss) from the correct document.
    Returns list of (filename, page_no, text) tuples.
    """
    # Same source as _has_survey_document: the memoised, all-file-type page set
    # the run already loaded, instead of a second glob + OCR-cache re-parse.
    _by_file = _doc_pages(session_id, selected_docs)
    if not _by_file:
        return []
    survey_kws = {"jir", "joint", "inspection", "mom", "minutes", "meeting"}
    pages = []
    try:
        for _fname, _fpages in _by_file.items():
            is_survey_doc = _legacy_kind(_fname, tuple(survey_kws), kinds, _SURVEY_KINDS)
            all_text = " ".join(t for _, _, t in _fpages)
            if not is_survey_doc:
                jir_score = 0
                if re.search(r"(?:date\s*of\s*survey|survey\s*date)\s*[:\-]?\s*\d", all_text, re.I): jir_score += 2
                if re.search(r"(?:held\s*in\s*presence|place\s*held\s*at)\s*[:\-]", all_text, re.I): jir_score += 2
                if re.search(r"(?:AKG\s*Ref|Joint\s*Inspection|Jain\s*Ref)\s*No", all_text, re.I): jir_score += 2
                if re.search(r"minutes\s*of\s*meeting", all_text, re.I): jir_score += 2
                if re.search(r"survey\s*particulars", all_text, re.I): jir_score += 2
                if re.search(r"(?:occurrence\s*of\s*loss|estimate\s*of\s*material)", all_text, re.I): jir_score += 1
                # AKG observation docs
                if re.search(r"OBSERVATIONS?\s*(?:&|AND)\s*FINDINGS?", all_text, re.I): jir_score += 3
                if re.search(r"ABOUT\s*SUBJECT\s*INCIDENT|SUBJECT\s*INCIDENT", all_text, re.I): jir_score += 3
                if re.search(r"theft\s*incident|fire\s*incident|loss\s*incident", all_text, re.I): jir_score += 2
                if re.search(r"we\s*visited|we\s*observed", all_text, re.I): jir_score += 2
                # NEW: detect documents with damage/loss content even without JIR keywords
                if re.search(r"(?:damage|stolen|theft|burglary|fire|flood).*(?:modules?|inverter|cable|panel|pipe)", all_text, re.I): jir_score += 2
                if re.search(r"(?:cause\s*of\s*loss|circumstances\s*of\s*loss|sequence\s*of\s*(?:events|mishap))", all_text, re.I): jir_score += 2
                if re.search(r"(?:extent\s*of\s*(?:loss|damage)|nature\s*(?:of|and)\s*(?:extent|damage))", all_text, re.I): jir_score += 2
                if re.search(r"(?:security\s*(?:guard|arrangement|detail)|cctv)", all_text, re.I): jir_score += 1
                if re.search(r"(?:FIR|first\s*information\s*report|police\s*station)", all_text, re.I): jir_score += 1
                if re.search(r"(?:claim\s*intimation|intimated\s*loss|estimated\s*loss)", all_text, re.I): jir_score += 1
                if jir_score >= 2:  # Lowered from 3 to 2 for better document detection
                    is_survey_doc = True
            if is_survey_doc:
                for _f, _pn, _t in _fpages:
                    if _t and _t.strip():
                        pages.append((_f, _pn, _t.strip()))
    except Exception:
        pass
    return pages


def _regex_scan(pages: List[Tuple[str,int,str]], schema) -> Dict[str,str]:
    full_text = "\n\n".join(t for _, _, t in pages)
    found: Dict[str,str] = {}
    for fdef in schema:
        key = fdef.key
        if key in found or not fdef.regex_hints: continue
        for hint in fdef.regex_hints:
            try: pat = re.compile(hint, re.IGNORECASE | re.DOTALL)
            except Exception: continue
            for src in [full_text] + [t for _,_,t in pages]:
                m = pat.search(src)
                if not m: continue
                if key == "policy_period" and m.lastindex and m.lastindex >= 2:
                    val = f"From {m.group(1)} To {m.group(2)}"
                elif m.lastindex:
                    val = m.group(1)
                    # Special: appointed_by returns name + email
                    if key == "appointed_by" and m.lastindex >= 2:
                        val = f"{m.group(1).strip()}\n{m.group(2).strip()}"
                else:
                    val = m.group(0)
                val = re.sub(r"\s+", " ", val.strip())[:400]
                if val and len(val) > 1 and not _is_garbage(val[:100]):
                    found[key] = val
                    break
            if key in found: break
    return found


def _batch_extract_llm(pages, schema, existing, router, sub_type="Solar") -> Dict[str,str]:
    from backend.rag.report_schema import SECTION_OBSERVATIONS
    obs_keys = {f.key for f in SECTION_OBSERVATIONS}
    # FIX: Only ask LLM for fields NOT already found by regex (saves time)
    # Priority fields: most important ones first, cap at 12 to keep prompt lean
    _PRIORITY_KEYS = ["insured","insurer","type_of_policy","policy_no","policy_period",
                       "date_of_loss","location_of_loss","appointed_by","date_of_appointment",
                       "affected_item_name","solar_project_capacity","erection_principal",
                       "erection_contractor","erection_project_location","wtg_total_capacity"]
    missing_all = [f for f in schema if f.key not in existing and f.llm_question
                   and f.key not in obs_keys and f.nested_table is None
                   and f.key not in {"sum_insured_table"}]
    # Put priority fields first, then others, cap at 12
    missing_priority = [f for f in missing_all if f.key in _PRIORITY_KEYS]
    missing_other = [f for f in missing_all if f.key not in _PRIORITY_KEYS]
    missing = (missing_priority + missing_other)[:12]

    nested_hints = [
        # IAR sum insured (Industrial All Risks)
        ("sum_insured_md_fire", "Sum Insured Section I Material Damage Fire (IAR policy only)? Number like 11,11,00,00,000.00. Strip leading I or garbage. null if burglary/theft policy."),
        ("sum_insured_md_mb",   "Sum Insured Section I Material Damage Machinery Breakdown (IAR only)? Number only. null if not present."),
        ("sum_insured_bi_fire", "Sum Insured Section II BI Fire LOP/FLOP (IAR only)? null if burglary/theft policy."),
        ("sum_insured_bi_mb",   "Sum Insured Section II BI Machinery LOP/MLOP (IAR only)? null if not present."),
        # Burglary/Theft sum insured
        ("sum_insured_item",    "Item Sum Insured (Burglary/Theft policies use this — look for 'Item SI' value)? Number like 84,00,00,000.00. null if IAR policy."),
        ("sum_insured_total",   "Total Sum Insured (Burglary/Theft policies — look for 'Total SI' value)? Number only. null if IAR policy."),
        ("sum_insured_loi",     "Limit of Indemnity (some policies use this)? null if not present."),
        # Item spec — standard
        ("item_make",   "Make/manufacturer of damaged item? null if not in docs."),
        ("item_model",  "Model of damaged item? null if not in docs."),
        ("item_serial", "Serial number of damaged item? null if not in docs."),
        ("item_yom",    "Year of manufacture of damaged item? null if not in docs."),
        # Item spec — flexible (for theft/burglary where Make/Model don't apply)
        ("item_quantity",    "Quantity of stolen/damaged items (e.g. '263 Nos')? null if Make/Model are available."),
        ("item_length",      "Length or size of stolen/damaged items (e.g. '5.07 KM', '1500 metres')? null if not specified."),
        ("item_rating",      "Rating or specification (e.g. '320 Wp', '4 Sq.mm')? null if not specified."),
        ("item_description", "Brief 1-line description of stolen/damaged items? null if Make/Model are available."),
    ]
    # Only ask for SI fields not already found by regex — cap at 6
    nested_needed = [(k,q) for k,q in nested_hints if k not in existing][:6]

    if not missing and not nested_needed: return {}
    # Skip if fewer than 4 fields missing — not worth a Haiku API call
    if len(missing) + len(nested_needed) < 4: return {}

    # Context: first 3 pages per file, tight budget to keep tokens low
    parts, budget = [], 4500
    seen: Dict[str,int] = {}
    for fn, pn, text in pages:
        lines = text.splitlines()
        legal_r = sum(1 for l in lines if _GARBAGE_TEXT.search(l)) / max(len(lines),1)
        if legal_r > 0.6: continue
        fc = seen.get(fn, 0)
        if fc >= 3: continue
        seen[fn] = fc + 1
        s = text[:500].strip()
        if s:
            parts.append(f"[{fn} p{pn}]\n{s}")
            budget -= len(s)
            if budget <= 0: break
    if not parts:
        for fn, pn, text in pages[:8]:
            s = text[:300].strip()
            if s: parts.append(f"[{fn} p{pn}]\n{s}")
    context = "\n\n".join(parts)
    if not context: return {}

    all_fields = "\n".join(f'  "{f.key}": "{f.llm_question}"' for f in missing)
    all_fields += "\n" + "\n".join(f'  "{k}": "{q}"' for k,q in nested_needed)

    prompt = f"""Extract insurance claim fields from these documents. Return ONLY valid JSON, no explanation.

RULES:
- insured: "COMPANY NAME\nFULL ADDRESS WITH PIN"  
- insurer: "COMPANY NAME\nOFFICE ADDRESS"
- appointed_by: "Mr. NAME (Designation)\nEmail: email@domain.com" (from intimation mail From: field)
- policy_period: "From DD/MM/YYYY To DD/MM/YYYY"
- policy_excess: exact % clause with minimum amount (must contain % and Rs/INR)
- solar_project_capacity: "AC - X MW / DC - Y MW"
- affected_item_name: physical item name only (e.g. "DC Cable", "Inverter-3", "Solar Modules")
- All sum insured fields: plain number like "1,54,81,60,000.00" (no Rs/INR prefix)
- null for fields not in documents

LABEL VARIATIONS (search for ALL of these when extracting):
- insured: look for "Insured", "Insured Name", "Principal", "Name of the Principal", "Assured", "Insured/Assured", "Name of Policyholder", "Name of Insured", "Contractor", "To," (in letter format)
- risk_location / location_of_loss: "Site of Erection", "Risk Location", "Risk Location Address", "Site of Risk", "Premises Address", "Insured Premises", "Location of Risk", "Site Address", "Address of premises to be insured"
- insurer: "Insurer", "Insurance Company", "Underwriter", "Company"

ADDRESS RULES:
- Strip junk like "CIN:", "GSTIN:", "Tel:", "Bank Details", "Stamp Duty", "Phone No:", "Authorized Signatory"
- Stop at pincode + optional "(India)"
- Skip lines that contain "/" between words (those are label fragments like "House No/ Building No/")
- Use only address-like lines with actual address content (commas, real place names, pincode)

Fields to extract:
{{
{all_fields}
}}

Documents:
{context}

JSON:"""
    all_keys = [f.key for f in missing] + [k for k,_ in nested_needed]
    questions = {f.key: f.llm_question for f in missing}
    questions.update(dict(nested_needed))

    def _clean_fields(data: Dict[str, Any], keys: List[str]) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for key in keys:
            val = data.get(key)
            if val and str(val).strip().lower() not in ("null", "none", "", "n/a"):
                c = _clean(str(val), key)
                if c and not _is_garbage(c):
                    out[key] = c
        return out

    try:
        from backend.llm.router import call_with_completion
        outcome = call_with_completion(router, "complete", prompt, task="fast")
        parsed = _robust_json_parse(outcome.text, all_keys)
        # A parseable object is still unusable when the provider says length,
        # and any repaired/salvaged object is diagnostic only.
        if outcome.complete and parsed.complete:
            omitted = [k for k in all_keys if k not in parsed.data]
            out = _clean_fields(parsed.data, all_keys)
        else:
            omitted = list(all_keys)
            out = {}
            log.warning("batch extraction incomplete (%s, parser_complete=%s); "
                        "decomposing %d requested field(s)", outcome.reason,
                        parsed.complete, len(omitted))

        # Omitted keys, or every key from an incomplete batch, are independent
        # logical units. Ask only for that field and accept only a complete,
        # unrepaired one-key JSON object. Explicit null remains genuinely absent.
        for key in omitted:
            SR.fail("STRICT_FIELD_EXTRACTION_INCOMPLETE")
            unit_prompt = f"""Extract ONE insurance claim field from the documents.
Return ONLY valid JSON with exactly this key. Use null when it is not present.
{{"{key}": "{questions.get(key, key)}"}}

Documents:
{context}

JSON:"""
            unit = call_with_completion(router, "complete", unit_prompt, task="fast")
            unit_parsed = _robust_json_parse(unit.text, [key])
            if unit.complete and unit_parsed.complete and key in unit_parsed.data:
                out.update(_clean_fields(unit_parsed.data, [key]))
            elif not unit.complete or not unit_parsed.complete:
                log.warning("batch field %s remains INCOMPLETE; leaving it missing", key)
        return out
    except Exception as e:
        log.debug("Batch LLM: %s", e)
        return {}


@SR.boundary
def _generate_observation(pages, fields, router, sub_type="Solar",
                          session_id=None, selected_docs=None) -> dict:
    """
    Generate Section 7 observations using JIR/MOM documents ONLY.
    If no JIR/MOM is uploaded → return empty (fields left blank).
    If JIR/MOM exists → use only those pages as context.
    This ensures observations are always based on actual survey findings.
    """
    EMPTY = {"incident_in_brief":"","our_observations":"","cause_of_loss":"",
             "paragraphs":[],"tables":[]}

    # Use passed pages (jir_pages from caller) + _get_survey_pages as backup
    survey_pages = [(fn,pn,tx) for fn,pn,tx in pages if tx and tx.strip()]
    if not survey_pages and session_id:
        try:
            survey_pages = _get_survey_pages(session_id, selected_docs)
        except Exception:
            pass

    # If still no JIR/MOM content — return empty
    if not survey_pages:
        return EMPTY

    # Build context from ALL available pages — JIR first, then policy, intimation, others
    # The AI needs full context from ALL documents to write rich, detailed observations
    parts, budget = [], 15000
    # Priority 1: JIR/survey pages (most relevant)
    for fn, pn, text in survey_pages[:15]:
        lines = text.splitlines()
        if sum(1 for l in lines if _GARBAGE_TEXT.search(l)) / max(len(lines),1) > 0.7:
            continue
        s = text[:2000].strip()
        if s:
            parts.append(f"[{fn} p{pn}]\n{s}")
            budget -= len(s)
            if budget <= 0:
                break

    if not parts:
        return EMPTY

    # Priority 2: ALWAYS supplement with ALL other document pages for complete context
    if session_id:
        try:
            all_doc_pages = _get_all_pages(session_id, selected_docs)
            for fn, pn, text in all_doc_pages:
                s = text[:1200].strip()
                if s and not any(s[:100] in p for p in parts):
                    parts.append(f"[{fn} p{pn}]\n{s}")
                    budget -= len(s)
                    if budget <= 0: break
        except Exception:
            pass

    context = "\n\n".join(parts)
    
    key_facts = " | ".join(
        f"{k.replace('_',' ').title()}: {v}" for k,v in fields.items()
        if v and k in {"insured","date_of_loss","affected_item_name",
                       "location_of_loss","policy_no","solar_project_capacity",
                       "type_of_policy","cause_of_loss_short","md_intimated_loss",
                       "date_of_survey","held_in_presence_of","insurer"}
    )[:800]

    # v23-final-v4: system prompt with exact-data + label-variation hints
    from backend.rag.narrative_quality import WRITING_CONTRACT
    _obs_sys = (
        WRITING_CONTRACT + "\n"
        f"You are a senior IRDA-certified insurance surveyor writing Section 8 for a {sub_type} claim. "
        f"CRITICAL RULE: Extract EXACT figures VERBATIM from documents. If JIR says '5970 metres' write "
        f"'5,970 metres' not 'approximately 6 km'. Keep item-by-item specifications and "
        f"quantities in their structured table. If the police document is an e-complaint, say 'e-complaint' not 'FIR'. "
        f"Read the admissible relevant documents; unverified statements are NOT evidence. "
        f"LABEL VARIATIONS: insured may also be called Principal/Assured/Policyholder/Contractor; "
        f"risk location may be called Site of Erection/Risk Location/Premises Address/Site of Risk. "
        f"Use resolved party roles; never assume different roles are the same person. "
        f"Use meaningful complete points only where needed. ➤ prefix for points. Dates DD-MM-YYYY. "
        f"NEVER include policy schedule details. NEVER apologize."
    )

    prompt = f"""Write THREE sections. Loss amount: {fields.get('md_intimated_loss','') or fields.get('estimated_loss','')}.

incident_in_brief: Chronological loss event and recorded police status. No project background or inventory. Use only the material points required.
cause_of_loss: Concise prose on supported cause, mechanism and uncertainty. No policy coverage conclusion. NO bullets or length quota.
our_observations: Distinct physical findings, tests, security and document-verification status. Keep inventory in its table. No minimum point count; retain correct attribution.

Known facts: {key_facts}

DOCUMENTS:
{context}

JSON only:
{{"incident_in_brief":"...", "our_observations":"...", "cause_of_loss":"..."}}"""
    try:
        from backend.llm.router import call_with_completion
        _obs_outcome = call_with_completion(
            router, "complete", prompt, task="deep", max_tokens=4000,
            system=_obs_sys)
        raw = _obs_outcome.text
        raw = re.sub(r"```json\s*","",raw)
        raw = re.sub(r"```\s*$","",raw).strip()
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m: raw = m.group(0)
        
        # FIX: LLM outputs literal newlines inside JSON string values which breaks json.loads().
        # Replace literal newlines inside quoted strings with \\n escape sequence.
        # Strategy: fix newlines between quotes by replacing them with \\n
        _obs_keys = ["incident_in_brief", "our_observations", "cause_of_loss"]
        _parsed = _robust_json_parse(raw, _obs_keys)
        if _obs_outcome.complete and _parsed.complete:
            data = dict(_parsed.data)
            _retry_keys = [k for k in _obs_keys if k not in data]
        else:
            # JSON repair/salvage is diagnostic only. A parseable object with
            # finish_reason=length is equally incomplete.
            data = {}
            _retry_keys = list(_obs_keys)
            log.warning("observation response incomplete (%s, parser_complete=%s); "
                        "decomposing its sections", _obs_outcome.reason,
                        _parsed.complete)

        _incomplete_units = []
        _directions = {
            "incident_in_brief": "Chronological incident and police status; only material points, no quota.",
            "our_observations": "Distinct physical findings and verification; only material points, no quota.",
            "cause_of_loss": "One prose paragraph on root cause, mechanism and evidence; no bullets.",
        }
        for _key in _retry_keys:
            SR.fail("STRICT_OBSERVATION_INCOMPLETE")
            _unit_prompt = f"""Write only the {_key} observation section.
{_directions[_key]}
Return ONLY valid JSON with exactly this key:
{{"{_key}": "..."}}

Known facts: {key_facts}

DOCUMENTS:
{context}

JSON:"""
            _unit = call_with_completion(
                router, "complete", _unit_prompt, task="deep", max_tokens=1800,
                system=_obs_sys)
            _unit_parsed = _robust_json_parse(_unit.text, [_key])
            if (_unit.complete and _unit_parsed.complete
                    and _key in _unit_parsed.data):
                data[_key] = _unit_parsed.data[_key]
            else:
                _incomplete_units.append(_key)
                log.warning("observation unit %s remains INCOMPLETE", _key)
        result = {k: _strip_md(str(data.get(k,"")))
                  for k in ("incident_in_brief","our_observations","cause_of_loss")}
        # Ensure bullet format for incident_in_brief and our_observations.
        # cause_of_loss is the EXCEPTION — it must stay as ONE flowing paragraph.
        for k in result:
            val = result[k]
            if not val:
                continue
            # cause_of_loss: flatten any bullets the AI may have produced
            if k == "cause_of_loss":
                # Strip bullet markers, collapse newlines, normalize spaces
                _flat = re.sub(r"^\s*[➤•*\-]\s*", "", val, flags=re.M)
                _flat = re.sub(r"\n+", " ", _flat)
                _flat = re.sub(r"\s{2,}", " ", _flat).strip()
                result[k] = _flat
                continue
            # For other fields: normalize bullet prefixes to ➤
            val = re.sub(r'➤\s*➤', '➤', val)
            val = re.sub(r'•\s*•', '•', val)
            val = val.replace('• ', '➤ ')
            result[k] = val
            if val and "➤" not in val and "•" not in val:
                sentences = [s.strip() for s in re.split(r'(?<=[.!])\s+', val) if s.strip()]
                if sentences:
                    result[k] = "\n".join(f"• {s}" for s in sentences)

        # ── POST-PROCESSING FILTER: remove names, bad-look points ────────────
        for k in result:
            result[k] = _filter_section8_bullets(result[k])

        # Check if we got non-empty results.
        # R-1: `_incomplete_units` is tracked independently of recovery. When
        # EVERY unit failed the values are all empty, and returning bare EMPTY
        # here dropped the marker — the surveyor then saw a blank section that
        # looked exactly like a case with nothing to observe. No value is
        # fabricated; only the existing marker survives.
        if any(v.strip() for v in result.values()) or _incomplete_units:
            return {**result, "paragraphs": [v for v in result.values() if v],
                    "tables": [], "_incomplete_units": _incomplete_units}
        log.debug("Obs LLM returned empty values")
        return EMPTY
    except Exception as e:
        log.warning("Obs LLM call failed: %s", e)
        return EMPTY


PREFETCH_MODES = ("auto", "open", "reextract")


def field_cache_current(ref_no: str, session_id: str, inventory: Optional[Dict[str, str]] = None) -> bool:
    """Whether the case's field-cache record was saved from the documents the case holds
    now (`inventory`, default: its active documents): its evidence digest equals the
    inventory's; a record from before the digest was kept counts only while no active
    document is newer than the record itself."""
    from backend.rag.field_cache import evidence_basis
    from backend.rag.ingestion import active_documents, inventory_digest, inventory_of
    docs = active_documents(session_id)
    inv = inventory if inventory is not None else inventory_of(docs)
    basis = evidence_basis(ref_no)
    if basis.get("digest"):
        return basis["digest"] == inventory_digest(inv)
    try:
        saved = datetime.fromisoformat(str(basis.get("updated") or ""))
    except ValueError:
        return False
    newest = max((os.path.getmtime(d["path"]) for d in docs), default=0)
    return datetime.utcfromtimestamp(newest) <= saved


_field_cache_current = field_cache_current


COMMON_STALE_TAG = "COMMON_NARRATIVE_STALE"
_CN_LABELS = {"about_the_insured": "About the Insured", "preamble": "Preamble",
              "item_description": "Item description", "page1_survey_brief": "Page-1 survey brief",
              "project_description": "Project details", "affected_items_specification":
              "Affected items specification", "incident_in_brief": "Incident in brief",
              "cause_of_loss": "Cause of loss", "nature_extent_of_damage": "Nature and extent of damage",
              "observation_and_findings": "Observation and findings", "our_observations": "Our observations"}


def _json_obj(raw) -> Dict[str, Any]:
    try:
        v = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _common_narrative_reuse(fields: Dict[str, Any], prov: Dict[str, Any],
                            prev_payload: Dict[str, Any], keys) -> Dict[str, Any]:
    """The case's COMMON narrative (About the Insured ...) against the evidence it was
    written from. A section the previous derived state wrote from THIS evidence revision
    (`_common_narrative_basis`, or -- a state from before the basis -- a section that run
    generated itself from the same `source_revision`) is reused: put in `fields`, so the
    generation skips it (no call). One written from other evidence is NOT put back here:
    it is regenerated, or kept and flagged (`_common_narrative_record`). Never the field
    cache's copy (its basis is unknown)."""
    from backend.rag.repo_narrative import common_basis_tag
    rev = str(fields.get("source_revision") or "")
    tag = common_basis_tag(rev)
    pf = (prev_payload or {}).get("fields") or {}
    pp = (prev_payload or {}).get("field_provenance") or {}
    basis = _json_obj(pf.get("_common_narrative_basis"))
    reused, stale = {}, {}
    for k in keys:
        old = pf.get(k)
        if not isinstance(old, str) or not old.strip() or str(fields.get(k) or "").strip():
            continue
        current = (basis.get(k) == tag) if basis else (
            bool(rev) and str(pf.get("source_revision") or "") == rev
            and str((pp.get(k) or {}).get("source") or "") == "repo_narrative")
        if current:
            fields[k] = old
            prov[k] = dict(pp.get(k) or {"source": "repo_narrative"}, reused_from_revision=rev[:12])
            reused[k] = tag
        else:
            stale[k] = (old, dict(pp.get(k) or {"source": "repo_narrative"}), str(basis.get(k) or ""))
    return {"tag": tag, "reused": reused, "stale": stale}


def _common_narrative_record(fields: Dict[str, Any], prov: Dict[str, Any], state: Dict[str, Any],
                             narr: Dict[str, Any], allowed: bool) -> None:
    """After the common narrative step: the basis of every section (`_common_narrative_basis`:
    the evidence revision + narrative rules it was written from), and -- where this run
    could not write narrative -- each section written from earlier evidence KEPT as it was,
    named in `_common_narrative_stale` and to the surveyor (COMMON_NARRATIVE_STALE), until
    the explicit regeneration."""
    basis = dict(state.get("reused") or {})
    made = {k for k, v in ((narr or {}).get("fields") or {}).items()
            if not str(k).startswith("_") and isinstance(v, str) and v.strip()}
    for k in made:                                     # written in THIS run, from this evidence
        basis[k] = state["tag"]
    kept = []
    for k, (old, old_prov, old_basis) in (state.get("stale") or {}).items():
        if k in made:
            continue                                   # regenerated from this evidence
        if not str(fields.get(k) or "").strip():
            fields[k] = old
            prov[k] = dict(old_prov, stale=True)
        basis[k] = old_basis
        kept.append(k)
    fields["_common_narrative_basis"] = json.dumps(basis, sort_keys=True)
    fields["_common_narrative_stale"] = ",".join(kept)
    from backend.rag.repo_fill import _replace_notes as _rn
    _rn(fields, "_coverage_notes", (COMMON_STALE_TAG,), [
        "%s: %s was written from earlier evidence (the case's documents changed since) - "
        "regenerate the narrative to update it from all the documents"
        % (COMMON_STALE_TAG, ", ".join(_CN_LABELS.get(k, k) for k in kept))] if kept else [])


VISITS_KEY = "_survey_visits"
VISITS_TAG = "SURVEY_VISITS"


def _record_survey_visits(repo: Dict[str, Any], fields: Dict[str, Any], prov: Dict[str, Any]) -> None:
    """(Fire ILA) The case's survey visits, from ALL its documents (survey_visits.visit_history,
    zero AI), stored as a derived fact (`_survey_visits`) -- the narrative, its staleness and
    the preamble read this one answer. Two or more are named to the surveyor, and so is a
    visit the case record's date of survey does not show (the field keeps the case record's
    value; an authorised override can print every visit)."""
    from backend.rag.repo_fill import _replace_notes as _rn
    try:
        from backend.rag.survey_visits import visit_history
        visits = visit_history(repo, fields, prov)
    except Exception as e:
        log.warning("survey visits not read: %s", e)
        visits = []
    fields[VISITS_KEY] = json.dumps(visits, ensure_ascii=False)
    notes = []
    if len(visits) >= 2:
        notes.append("%s: %d survey visits are established - %s" % (VISITS_TAG, len(visits), ", ".join(
            "%s (%s)" % (v["display"], " / ".join(v.get("sources") or []) or "record") for v in visits)))
        from backend.rag.survey_visits import dates_of
        api_days = set(dates_of(fields.get("date_of_survey"))) if str(
            (prov.get("date_of_survey") or {}).get("source") or "") in ("website_api", "api") else set()
        beyond = [v["display"] for v in visits if api_days and not (api_days & {tuple(d) for d in v["dates"]})]
        if beyond:
            notes.append("%s_BEYOND_CASE_RECORD: the case record's date of survey shows %s; our survey records "
                         "also establish %s - the DATE OF SURVEY field keeps the case record's value"
                         % (VISITS_TAG, str(fields.get("date_of_survey") or "").replace(";", ","), ", ".join(beyond)))
    _rn(fields, "_coverage_notes", (VISITS_TAG,), notes)


def regenerate_common_narrative(session_id: str, department: str, sub_type: str = "") -> List[str]:
    """EXPLICIT (the surveyor's narrative regeneration): rewrite the common narrative
    sections the derived state names as written from earlier evidence
    (`_common_narrative_stale`; the Fire ILA's About the Insured also when it was never
    written) from ALL the current documents, and store them -- with their evidence basis --
    in the department's derived state. Returns the keys rewritten ([] when nothing was
    stale, a prefetch is running, or the provider did not complete them: the old text and
    its stale flag then stay)."""
    from backend.rag.ingestion import IngestionPipeline
    from backend.rag.doc_repo import load_repo
    from backend.rag.repo_narrative import generate_narrative, common_basis_tag
    from backend.llm.router import get_router, case_scope
    pipeline = IngestionPipeline(session_id)
    profile = str(department or "Engineering").strip() or "Engineering"
    with _LOCK_REGISTRY:
        _lock = _PREFETCH_LOCKS.setdefault((session_id, profile), threading.Lock())
        _got = _lock.acquire(blocking=False)
    if not _got:
        return []                      # a prefetch is re-deriving the case right now
    try:
        pf = dict(pipeline.get_report_prefetch(department) or {})
        fields = dict(pf.get("fields") or {})
        if pf.get("status") != "ready" or not fields:
            return []
        _fire = profile.lower() == "fire"
        keys = [k for k in str(fields.get("_common_narrative_stale") or "").split(",") if k]
        if _fire and not str(fields.get("about_the_insured") or "").strip() and "about_the_insured" not in keys:
            keys.append("about_the_insured")
        repo = load_repo(session_id) or {}
        if not keys or not repo.get("documents"):
            return []
        repo["_department"] = profile
        work = {k: v for k, v in fields.items() if k not in keys}
        with case_scope(session_id, "common_narrative"):
            narr = generate_narrative(repo, work, get_router(), sub_type=sub_type or pf.get("sub_type") or "",
                                      cache_bundle=repo.get("_cache_bundle", ""), only_missing=False,
                                      keys=set(keys))
        made = {k: v for k, v in (narr.get("fields") or {}).items()
                if k in keys and isinstance(v, str) and v.strip()}
        if not made:
            return []
        prov = dict(pf.get("field_provenance") or {})
        basis = _json_obj(fields.get("_common_narrative_basis"))
        tag = common_basis_tag(str(fields.get("source_revision") or ""))
        for k, v in made.items():
            fields[k] = v
            prov[k] = {"source": "repo_narrative", "regenerated": True}
            basis[k] = tag
        left = [k for k in keys if k not in made]
        fields["_common_narrative_basis"] = json.dumps(basis, sort_keys=True)
        fields["_common_narrative_stale"] = ",".join(left)
        from backend.rag.repo_fill import _replace_notes as _rn
        _rn(fields, "_coverage_notes", (COMMON_STALE_TAG,), [
            "%s: %s was written from earlier evidence (the case's documents changed since) - regenerate "
            "the narrative to update it from all the documents"
            % (COMMON_STALE_TAG, ", ".join(_CN_LABELS.get(k, k) for k in left))] if left else [])
        pipeline.set_report_prefetch(dict(pf, fields=fields, field_provenance=prov,
                                          updated_at=datetime.utcnow().isoformat()), profile=department)
        return sorted(made)
    finally:
        _lock.release()


def _cached_text_chars(path: str) -> Optional[int]:
    """The document's text length from what is ALREADY stored (the OCR cache, or a local
    read of a text format) -- never a new OCR; None when unknown."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".txt", ".docx", ".xlsx"):
            from backend.rag.ingestion import _extract_text_from_file
            return sum(len(d.text or "") for d in _extract_text_from_file(path))
        from backend.ocr.engine import _load_cache
        c = _load_cache(path) or {}
        pages = c.get("pages") or []
        return sum(len(str(p.get("text") or "")) for p in pages) if pages else None
    except Exception:
        return None


def reextract_plan(session_id: str, department: str) -> Dict[str, Any]:
    """What an explicit Re-Extract of this case would do -- a READ (no provider call, no OCR,
    nothing written): the active documents it re-reads (new / replaced: a paid extraction),
    the ones whose stored facts it reuses, the reused ones it re-reads only where an earlier
    extraction was incomplete, the common narrative sections it rewrites (written from
    earlier evidence), and an ESTIMATE of that extraction + narrative cost."""
    import math
    from backend.rag.ingestion import IngestionPipeline, active_documents, inventory_of, inventory_changes
    from backend.rag.doc_repo import load_repo, fire_policy_read_incomplete
    pf = IngestionPipeline(session_id).get_report_prefetch(department) or {}
    docs = (load_repo(session_id) or {}).get("documents") or {}
    active = active_documents(session_id)
    changes = inventory_changes(pf.get("evidence_inventory") if isinstance(pf.get("evidence_inventory"), dict)
                                else None, inventory_of(active))
    changed = set(changes.get("added") or []) | set(changes.get("replaced") or [])
    from backend.policy_engine import engine_version as _pe_version
    _policy_reread = str(department or "").strip().lower() == "fire" and _pe_version() != "v2"
    to_read, reused, retry = [], [], []
    for d in active:
        rec = docs.get(d["name"]) or {}
        same = (rec.get("file_sha256") == d["sha256"]) if rec.get("file_sha256") else (
            bool(rec) and d["name"] not in changed)
        # a Fire policy whose one read left windows unread is read again whole (doc_repo, v1)
        if rec.get("fields") and same and not (_policy_reread and fire_policy_read_incomplete(rec)):
            reused.append(d["name"])
            if rec.get("incomplete_windows") and not rec.get("policy_read"):
                retry.append(d["name"])
        else:
            to_read.append(d["name"])
    win = int(os.getenv("REPO_BUNDLE_DOC_MAX_CHARS", "60000") or 60000)
    cpt = max(1, int(os.getenv("TOKEN_CHARS_PER_TOKEN", "4") or 4))
    calls, usd, unknown = 0, 0.0, []
    try:
        from backend.llm.router import task_model, estimate_token_cost, price_basis
        model = task_model("deep")
        basis = price_basis(model)
    except Exception:
        model, basis, estimate_token_cost = "", "unknown", None
    paths = {d["name"]: d["path"] for d in active}
    for n in to_read + retry:
        chars = _cached_text_chars(paths[n])
        if chars is None:
            unknown.append(n)
            chars = win // 2
        n_calls = max(1, math.ceil(chars / win)) if n in to_read else 1
        calls += n_calls
        if estimate_token_cost:
            usd += n_calls * estimate_token_cost(model, min(chars, win) // cpt + 3000, 0, 1500)
    stale = [k for k in str((pf.get("fields") or {}).get("_common_narrative_stale") or "").split(",") if k]
    if estimate_token_cost and stale:
        usd += len(stale) * estimate_token_cost(model, 20000, 15000, 1200)
    return {"documents": len(active), "evidence_changes": changes, "read": to_read, "reused": reused,
            "retry_incomplete": retry, "common_narrative": stale,
            "estimate": {"extraction_calls": calls, "narrative_calls": len(stale), "usd": round(usd, 4),
                         "model": model, "price_basis": basis, "text_length_unknown": unknown,
                         "note": "an ESTIMATE from the configured rates, never an invoice; the policy "
                                 "relevance check may add one classification call"}}


def report_on_record(session_id: str) -> bool:
    """Whether the case already holds a report of its own: a saved workspace report or a
    report-type narrative asset (uploads/<case>/reports/<TYPE>.json | .narrative.json)."""
    from backend.rag.ingestion import session_upload_dir
    d = os.path.join(session_upload_dir(session_id), "reports")
    try:
        return any(n.endswith(".json") and n.split(".", 1)[0].upper() in ("ILA", "FSR")
                   for n in os.listdir(d))
    except OSError:
        return False


def precompute_report_assets(
    session_id: str,
    selected_docs: Optional[List[str]] = None,
    include_observation: bool = True,
    department: str = "",
    report_type: str = "ILA",
    sub_type: str = "",
    mode: str = "",
) -> Dict[str,Any]:
    """The ONE prefetch: every report fact re-derived from ALL the case's active documents
    (a document already extracted from the same text is reused, never re-read).

    mode -- WHO asked, which decides only the paid NARRATIVE step, never the facts:
      'auto'       the upload's background run;
      'open' / ''  the Report Builder preparing the case;
      'reextract'  the surveyor's explicit Re-Extract.
    A common narrative section (About the Insured ...) is reused while the evidence it was
    written from is unchanged (`_common_narrative_basis`). Written from earlier evidence it
    is regenerated on an explicit Re-Extract or while the case holds no report yet; on any
    other run it is kept, flagged `_common_narrative_stale` for the explicit regeneration,
    and no paid narrative call is made. Re-Extract also re-reads the pages an earlier
    extraction left incomplete."""
    from backend.rag.report_schema import get_schema, detect_sub_type
    from backend.rag.ingestion import IngestionPipeline
    from backend.llm.router import get_router
    try:
        from backend.rag.query_engine import _extract_report_fields_internal
    except ImportError:
        _extract_report_fields_internal = None

    if not str(department or "").strip():
        # No department named: the format the case's own claim record names, else
        # NOTHING runs -- an unidentified claim is never prepared (and billed) on a
        # guessed Engineering format. A named department is used as named.
        from backend.api.upload import report_profile_state
        _state = report_profile_state(session_id)
        if _state.get("status") != "RESOLVED" or not _state.get("department"):
            log.warning("prefetch for %s not started: %s", session_id, _state.get("reason"))
            return {"status": "confirmation_required", "profile": _state}
        department = _state["department"]
        report_type = report_type or _state.get("report_type") or "ILA"
        sub_type = sub_type or _state.get("sub_type") or ""
    # an explicit department keeps the sub-type older clients relied on (Marine
    # has no implicit one: its format is named by the case record or the caller)
    sub_type = sub_type or {"engineering": "Solar", "fire": "Fire"}.get(
        str(department).strip().lower(), "")

    pipeline = IngestionPipeline(session_id)
    profile = str(department or "Engineering").strip() or "Engineering"

    # ── One run per session at a time ────────────────────────────────────────
    # This is the only expensive stage in the product (per-document structured
    # extraction + narrative). Both the upload background thread and
    # POST /report/prefetch/{sid}/refresh call it, and the Report Builder
    # re-posts refresh on every Streamlit rerun while the status is not ready —
    # so without this guard a poll loop starts a second, third, fourth full
    # generation of the SAME case concurrently. Each one bills separately.
    # One lock per case, kept only while cases are actively worked. A long-lived
    # server that serves thousands of cases must not accumulate one lock and one
    # coverage-note list per case for ever; an idle case's lock is never held,
    # so dropping it is safe and it is recreated on the next run.
    #
    # The sweep, the lookup and the try-acquire happen together under
    # _LOCK_REGISTRY. Sweeping outside it is a race that defeats the very guard
    # this block is: between another thread's setdefault and its acquire, its
    # (not yet held) lock could be swept away, the next caller would create a
    # SECOND lock for the same case, and two full prefetches of one case would
    # run - and bill - concurrently.
    with _LOCK_REGISTRY:
        if len(_PREFETCH_LOCKS) > 64:
            for _k, _l in list(_PREFETCH_LOCKS.items()):
                if _k != (session_id, profile) and _l.acquire(blocking=False):
                    _l.release()
                    _PREFETCH_LOCKS.pop(_k, None)
                    _COVERAGE_NOTES.pop(_k, None)
        _lock = _PREFETCH_LOCKS.setdefault((session_id, profile), threading.Lock())
        _got = _lock.acquire(blocking=False)
    if not _got:
        log.info("prefetch already running for %s — reusing the in-flight run", session_id)
        return pipeline.get_report_prefetch(profile) or {"status": "running"}
    try:
        # P1-K: attribute every provider call made under this run to the case.
        # The ledger is per-case; the process telemetry stays as it was.
        from backend.llm.router import case_scope
        with case_scope(session_id, "prefetch", report_type=report_type):
            try:
                SR.checkpoint()
                result = _precompute_report_assets(
                    pipeline, session_id, selected_docs, include_observation,
                    department, report_type, sub_type,
                    mode if mode in PREFETCH_MODES else "open")
                SR.checkpoint()
                return result
            except SR.StrictProviderAttemptFailed as exc:
                result = {"status": exc.status, "reason": exc.reason}
                pipeline.set_report_prefetch(result, profile=department)
                return result
    finally:
        _lock.release()


def _precompute_report_assets(
    pipeline,
    session_id: str,
    selected_docs: Optional[List[str]] = None,
    include_observation: bool = True,
    department: str = "Engineering",
    report_type: str = "ILA",
    sub_type: str = "Solar",
    mode: str = "open",
) -> Dict[str,Any]:
    from backend.rag.report_schema import get_schema, detect_sub_type
    from backend.llm.router import get_router
    try:
        from backend.rag.query_engine import _extract_report_fields_internal
    except ImportError:
        _extract_report_fields_internal = None

    start = time.time()
    router = get_router()
    # The previous COMPLETE derived state stays readable while this run works (a report
    # generated, or an autosave compared, meanwhile reads it -- never an empty field set)
    # and is restored intact when the run fails; only a finished run replaces it.
    _prev_payload = dict(pipeline.get_report_prefetch(department) or {})
    # a 'running' state that still carries fields is a run that never finished (a crash): its
    # fields are the last COMPLETE state (only a ready state's fields are carried while running)
    _prev_ready = (_prev_payload.get("status") in ("ready", "running")
                   and isinstance(_prev_payload.get("fields"), dict) and bool(_prev_payload.get("fields")))
    if _prev_ready:
        _prev_payload["status"] = "ready"
    _now = datetime.utcnow().isoformat()
    pipeline.set_report_prefetch(
        dict(_prev_payload, status="running", department=department, started_at=_now, updated_at=_now,
             previous_status=_prev_payload.get("status", ""), mode=mode) if _prev_ready else
        {"status":"running","department":department, "started_at":_now,"updated_at":_now, "mode": mode},
        profile=department)
    # Who asked decides only the paid NARRATIVE step (precompute_report_assets): the
    # explicit Re-Extract, or a case with no report of its own yet, may write it.
    _report_on_record = report_on_record(session_id)
    _narrative_allowed = mode == "reextract" or not _report_on_record
    try:
        _record_extraction_event(session_id, report_type, sub_type, department, selected_docs, include_observation)
    except Exception as e:
        log.debug("report count tracking skipped: %s", e)

    try:
        all_pages = _get_all_pages(session_id, selected_docs)
        log.info("⏱ [%.1fs] pages loaded: %d", time.time()-start, len(all_pages))
        # Only "auto" asks to be detected. It used to run for "Solar" too and
        # throw the answer away — the sub_type the user chose is the one that
        # is used, so detecting it again decided nothing.
        if sub_type == "auto" and all_pages:
            sub_type = detect_sub_type(" ".join(t for _,_,t in all_pages[:5]))
        # The Fire department's prefetch is ONE slot whichever Fire report asked for it (the Fire
        # ILA, or the Bajaj General Fire FSR, which composes from the same facts): its extraction
        # schema is the Fire profile's, so the slot never depends on the requesting report type.
        schema = (get_schema(department, "ILA", "Fire") if str(department or "").strip().lower() == "fire"
                  else get_schema(department, report_type, sub_type))
        # FIRE ILA PROFILE. The policy is read ONCE, by doc_repo's Fire question;
        # every legacy path below that would send policy text to a model again
        # (excess re-extraction, the consolidated rich-content fallback, the
        # legacy recovery pass) is switched off for it. The Fire ILA's own
        # narrative is generated on demand at report time (api/report).
        _fire = str(department or "").strip().lower() == "fire"
        # Fire ILA: a legacy page selector asks a document's CONTENT what it is (a file
        # name is never evidence -- `_legacy_kind`); the other families are unchanged
        _kinds = _doc_kinds(all_pages) if _fire else None

        fields: Dict[str,str] = {}
        prov: Dict[str,Any] = {}

        # ── PRIORITY 1: Load website API fields (instant, highest priority) ──
        _api_fields: Dict[str,str] = {}
        try:
            from backend.api.case_api import load_api_fields
            _api_fields = load_api_fields(session_id)
            if _api_fields:
                for k, v in _api_fields.items():
                    if v and not k.startswith("_"):  # skip _api_* internal keys
                        fields[k] = str(v).strip()
                        prov[k] = {"source": "website_api"}
                log.info("⏱ [%.1fs] Website API fields loaded: %d", time.time()-start, len(_api_fields))
        except Exception as e:
            log.debug("Website API fields not available: %s", e)

        # ── PRIORITY 1b: Field cache lookup (v23-final-v5) ──
        # If this ref_no already has cached fields from a previous FSR/ILA run,
        # reuse the common fields. Saves re-extraction time and AI cost for
        # everything except the report-type-specific bullets.
        _ref_no = fields.get("ref_no", "") or _api_fields.get("ref_no", "")
        _cached_common: Dict[str, str] = {}
        _cache_hit = False
        # EVIDENCE-AWARE: a cached field set is reused only while it was saved from the
        # SAME documents (field_cache.evidence_digest; an older record only while no
        # active document is newer than it). Saved from earlier evidence, its values are
        # earlier REPORT output, never a fact that may outrank or block what the current
        # documents produce. A narrative key never comes from here at all: the common
        # narrative is reused only with the evidence revision it was written from (below).
        from backend.rag.ingestion import sanitize_id as _sid_inv
        _evidence_inventory = dict(_INVENTORY.get(_sid_inv(session_id)) or {})
        try:
            from backend.rag.field_cache import (
                load_common_fields as _fc_load,
                has_cache as _fc_has,
                get_cached_report_types as _fc_types,
            )
            if _ref_no and _fc_has(_ref_no) and not _field_cache_current(_ref_no, session_id,
                                                                           _evidence_inventory):
                log.info("field cache for %s was saved from other evidence - not reused "
                         "(the documents changed since)", _ref_no)
            elif _ref_no and _fc_has(_ref_no):
                from backend.rag.repo_narrative import COMMON_NARRATIVE_KEYS as _cn_all
                _cached_common = {k: v for k, v in _fc_load(_ref_no).items() if k not in _cn_all}
                if _cached_common:
                    _cache_hit = True
                    _cached_types = _fc_types(_ref_no)
                    log.info("⏱ [%.1fs] Field cache HIT for %s — %d common fields (prev reports: %s)",
                             time.time()-start, _ref_no, len(_cached_common), _cached_types)
                    # API > Cache priority: cache only fills fields NOT already in API
                    for k, v in _cached_common.items():
                        if k not in fields and v:
                            fields[k] = str(v).strip()
                            prov[k] = {"source": "field_cache",
                                       "from_report_types": _cached_types}
        except Exception as e:
            log.debug("Field cache load skipped: %s", e)

        # Profile-based (skip fields already filled by API)
        if _extract_report_fields_internal:
            try:
                base, p2 = _extract_report_fields_internal(session_id, selected_docs)
                for k,v in base.items():
                    if k in _api_fields:
                        continue  # API data takes priority
                    if v:
                        c = _clean(str(v), k)
                        if c: fields[k]=c
                prov.update({k2:v2 for k2,v2 in (p2 or {}).items() if k2 not in _api_fields})
            except Exception: pass
        log.info("⏱ [%.1fs] profile extract done", time.time()-start)

        # Regex scan
        if all_pages:
            for k,v in _regex_scan(all_pages, schema).items():
                if k not in fields and v:
                    c = _clean(v, k)
                    if c: fields[k]=c; prov[k]={"source":"regex"}
        log.info("⏱ [%.1fs] regex scan done: %d fields", time.time()-start, len(fields))

        # Post-process known extraction errors.
        # S-1/P-3: when the repo policy pipeline is going to run, its structured
        # `excess[]` is the authoritative source for `policy_excess` and would
        # overwrite anything the legacy AI call produced here. Defer that call
        # rather than pay for it twice; it runs after the repo stage only if
        # the value is still missing.
        # (Fire: deferred, and the deferred call is then never made.)
        # POLICY_ENGINE=v2 (read once per run): the policy engine's projection is
        # the ONE policy writer; every v1 policy AI / regex fallback below is off.
        from backend.policy_engine import engine_version as _pe_version
        _pe_v2 = _pe_version() == "v2"
        _defer_excess = (((os.getenv("USE_REPO_PIPELINE", "false").lower() == "true"
                           or _fire) and bool(all_pages)) or _pe_v2)
        fields = _post_process_fields(fields, all_pages, _api_fields,
                                      defer_policy_excess=_defer_excess, kinds=_kinds)
        log.info("⏱ [%.1fs] post-process done: %d fields", time.time()-start, len(fields))

        # Propagate sum_insured
        if "sum_insured_table" in fields and "sum_insured_md_fire" not in fields:
            fields["sum_insured_md_fire"] = fields["sum_insured_table"]

        # Build full_text for ALL regex searches below
        full_text = "\n\n".join(t for _, _, t in all_pages)

        # ── IAR Sum Insured regex fallback ───────────────────────────────────
        # Extract Section I MD Fire AND MD MB (Machinery Breakdown) amounts
        # These are often in separate tables in the policy document
        if _is_blankish(fields.get("sum_insured_md_fire")):
            m = re.search(
                r"Section\s*I\s*:\s*Material\s*Damage\s*\(Fire\)\s*\n?\s*([\d,]{8,}\.\d{2})",
                full_text, re.I)
            if m:
                fields["sum_insured_md_fire"] = m.group(1).strip()
                prov["sum_insured_md_fire"] = {"source": "regex_iar"}

        if _is_blankish(fields.get("sum_insured_md_mb")):
            # Look for Machinery Breakdown in COVERAGE DETAILS table
            m = re.search(
                r"(?:Section\s*I\s*:\s*Material\s*Damage\s*\(Machinery\s*Breakdown|"
                r"SECTION\s*I:\s*MACHINERY\s*BREAKDOWN)"
                r"[^\n]{0,100}?\n?\s*([\d,]{8,}\.\d{2})",
                full_text, re.I)
            if m:
                fields["sum_insured_md_mb"] = m.group(1).strip()
                prov["sum_insured_md_mb"] = {"source": "regex_iar"}
            else:
                # Try separate table: "SECTION I: MACHINERY BREAKDOWN... Total 1,31,59,36,000.00"
                m2 = re.search(
                    r"MACHINERY\s*BREAKDOWN[\s\S]{0,500}?Total\s*\n?\s*([\d,]{8,}\.\d{2})",
                    full_text, re.I)
                if m2:
                    fields["sum_insured_md_mb"] = m2.group(1).strip()
                    prov["sum_insured_md_mb"] = {"source": "regex_iar_mb_table"}

        if _is_blankish(fields.get("sum_insured_bi_fire")):
            m = re.search(
                r"(?:Section\s*II\s*:\s*Business\s*Interruption\s*\(Fire|"
                r"FLOP\s*(?:Annual\s*Gross\s*Profit|Sum\s*Insured))\s*\n?\s*([\d,]{8,}\.\d{2})",
                full_text, re.I)
            if m:
                fields["sum_insured_bi_fire"] = m.group(1).strip()
                prov["sum_insured_bi_fire"] = {"source": "regex_iar"}

        if _is_blankish(fields.get("sum_insured_bi_mb")):
            m = re.search(
                r"(?:Section\s*II\s*:\s*Business\s*Interruption\s*\(Machinery|"
                r"MLOP\s*Sum\s*Insured)\s*\n?\s*([\d,]{8,}\.\d{2})",
                full_text, re.I)
            if m:
                fields["sum_insured_bi_mb"] = m.group(1).strip()
                prov["sum_insured_bi_mb"] = {"source": "regex_iar"}

        # ── Burglary/Theft Sum Insured regex fallback ────────────────────────
        # Applies globally — any policy mentioning "Item SI", "Total SI", or
        # "Limit of Indemnity" will be picked up even if LLM misses it.
        # (full_text already defined above)

        if _is_blankish(fields.get("sum_insured_item")):
            # Match variants:
            #  - "Item SI Item Premium\n<row data ...>             84,00,00,000.00       84.00"
            #    (column-wrapped table format — value is buried in row data)
            #  - "Item SI: Rs 84,00,00,000.00"
            #  - "Item Sum Insured ..."
            #  - "Item to be insured ..."
            #
            # Strategy: lazy [\s\S] match across newlines to find a sufficiently large
            # currency value (>= 7 digits) within 400 chars of the "Item SI" header.
            # We require .DD format (2 decimals) to avoid matching counts/quantities.
            m = re.search(
                r"Item\s*SI(?:\s+Item\s*Premium)?[\s\S]{0,400}?\b([1-9][\d,]{7,}\.\d{2})\b",
                full_text, re.I)
            if not m:
                # "Item to be insured" / "Sum to be insured" labels (common in Burglary forms)
                m = re.search(
                    r"(?:Item|Sum)\s*to\s*be\s*insured[\s\S]{0,300}?\b([1-9][\d,]{7,}\.\d{2})\b",
                    full_text, re.I)
            if not m:
                # Last resort: original column-anchored format
                m = re.search(
                    r"Item\s*SI[^\n]{0,200}(?:\n|:)\s*[-–:]?\s*(?:Rs\.?|INR)?\s*"
                    r"([\d,]{5,}(?:\.\d{1,2})?)",
                    full_text, re.I)
            if m:
                v = m.group(1).strip().strip(",")
                if v and len(v.replace(",","").replace(".","")) >= 7:
                    fields["sum_insured_item"] = v
                    prov["sum_insured_item"] = {"source": "regex_fallback"}

        if _is_blankish(fields.get("sum_insured_total")):
            v = total_si_from_text(full_text)
            if v:
                fields["sum_insured_total"] = v
                prov["sum_insured_total"] = {"source": "regex_fallback"}

        if _is_blankish(fields.get("sum_insured_loi")):
            # Require Limit of Indemnity to be followed closely by a currency+number
            # (avoids matching prose like "Limit of Indemnity against such loss...")
            m = re.search(
                r"Limit\s*of\s*Indemnity\s*[:\-]?\s*(?:Rs\.?|INR|\\u20B9)\s*([\d,]{5,}(?:\.\d{1,2})?)",
                full_text, re.I)
            if not m:
                # Alt: "LoI" abbreviation
                m = re.search(
                    r"\bLoI\s*[:\-]?\s*(?:Rs\.?|INR|\\u20B9)\s*([\d,]{5,}(?:\.\d{1,2})?)",
                    full_text, re.I)
            if m:
                v = m.group(1).strip().strip(",")
                if v and len(v.replace(",","")) >= 6:
                    fields["sum_insured_loi"] = v
                    prov["sum_insured_loi"] = {"source": "regex_fallback"}

        # Generic single-line Sum Insured fallback for non-IAR policies.
        # If policy has one consolidated sum insured and no MD/FLOP/MLOP breakup,
        # map it to sum_insured_item so the report shows a single row.
        pol_type = (fields.get("type_of_policy", "") or "").lower()
        has_iar_breakup = any(not _is_blankish(fields.get(k)) for k in (
            "sum_insured_md_fire", "sum_insured_md_mb", "sum_insured_bi_fire", "sum_insured_bi_mb"
        ))
        if (
            not has_iar_breakup
            and _is_blankish(fields.get("sum_insured_item"))
            and _is_blankish(fields.get("sum_insured_total"))
            and any(w in pol_type for w in ("burglary", "theft", "shopkeeper", "money", "fidelity"))
        ):
            gm = re.search(
                r"(?:Sum\s*Insured|Total\s*Sum\s*Insured)\s*[:\-]?\s*(?:Rs\.?|INR)?\s*([\d,]{5,}(?:\.\d{1,2})?)",
                full_text,
                re.I,
            )
            if gm:
                gv = gm.group(1).strip().strip(",")
                if gv and len(gv.replace(",", "")) >= 6:
                    fields["sum_insured_item"] = gv
                    prov["sum_insured_item"] = {"source": "regex_generic_sum_insured"}


        # LLM: ONLY for missing fields (FIX: regex-found fields skipped → faster)
        llm_fields: Dict[str,str] = {}
        obs: Dict[str,str] = {}  # Initialize obs for nonlocal access
        obs: Dict[str,Any] = {"incident_in_brief":"","our_observations":"","cause_of_loss":"","paragraphs":[],"tables":[]}
        field_to = int(os.getenv("REPORT_LLM_BATCH_TIMEOUT_SEC","60"))
        obs_to   = int(os.getenv("REPORT_LLM_OBSERVATION_TIMEOUT_SEC","90"))

        # Detect JIR or MOM among uploaded docs (by filename or OCR content)
        _SURVEY_KWS = ("jir","joint","inspection","mom","minutes","meeting","survey")
        jir_pages = [(fn,pg,tx) for fn,pg,tx in all_pages
                     if _legacy_kind(fn, _SURVEY_KWS, _kinds, _SURVEY_KINDS)]
        # Also check content if no filename match
        if not jir_pages:
            for fn, pg, tx in all_pages:
                # Require STRONG JIR markers — not just passing mention of "survey"
                jir_score = 0
                if re.search(r"(?:date\s*of\s*survey|survey\s*date)\s*[:\-]?\s*\d", tx, re.I): jir_score += 2
                if re.search(r"(?:held\s*in\s*presence|place\s*held\s*at)\s*[:\-]", tx, re.I): jir_score += 2
                if re.search(r"(?:AKG\s*Ref|Joint\s*Inspection|Jain\s*Ref)\s*No", tx, re.I): jir_score += 2
                if re.search(r"minutes\s*of\s*meeting", tx, re.I): jir_score += 2
                if re.search(r"(?:occurrence\s*of\s*loss|estimate\s*of\s*material|cause\s*of\s*loss\s*[:\-])", tx, re.I): jir_score += 1
                if re.search(r"survey\s*particulars", tx, re.I): jir_score += 2
                # NEW: Catch AKG survey observation docs (like 35MW_Selectable_OCR)
                if re.search(r"OBSERVATIONS?\s*(?:&|AND)\s*FINDINGS?", tx, re.I): jir_score += 3
                if re.search(r"ABOUT\s*SUBJECT\s*INCIDENT|ABOUT\s*THE\s*INCIDENT|SUBJECT\s*INCIDENT", tx, re.I): jir_score += 3
                if re.search(r"theft\s*incident|fire\s*incident|loss\s*incident", tx, re.I): jir_score += 2
                if re.search(r"we\s*visited|we\s*observed|during\s*(?:our\s*)?(?:visit|survey|inspection)", tx, re.I): jir_score += 2
                if jir_score >= 3:
                    jir_pages.append((fn, pg, tx))
        has_jir = len(jir_pages) > 0

        # Survey fields only from JIR/MOM — clear if no such doc uploaded
        _SURVEY_JIR_KEYS = {"date_of_survey","held_in_presence_of","place_held_at",
                             "is_different_than_intended","reason_of_delay"}
        if not has_jir:
            for k in _SURVEY_JIR_KEYS:
                fields.pop(k, None)
        else:
            # Default survey fields when JIR present but field not explicitly found
            if not fields.get("is_different_than_intended"):
                fields["is_different_than_intended"] = "No"
            if not fields.get("reason_of_delay"):
                fields["reason_of_delay"] = "N.A."

        # ── JIR regex extraction (security, capacity, AKG ref, etc.) ─────────
        # Run SYNCHRONOUSLY before the LLM thread. Previously this lived inside
        # _run_llm() and silently failed when the LLM thread timed out, which is
        # why Security Details / CCTV / capacity DC went missing in some reports.
        if has_jir and jir_pages:
            jir_full_pre = " ".join(tx for _, _, tx in jir_pages)
            try:
                jir_extracted = _extract_jir_regex_fields(jir_full_pre, fields)
                for k, v in jir_extracted.items():
                    if v and _is_blankish(fields.get(k)):
                        fields[k] = _clean(v, k)
                        prov[k] = {"source": "jir_regex"}
            except Exception as e:
                log.debug("JIR regex extraction failed: %s", e)

            # Also run survey-particulars parsing here, not just inside the thread
            try:
                jir_text_for_survey = "\n\n".join(tx for _, _, tx in jir_pages[:6])
                survey_vals = _parse_survey_fields(jir_text_for_survey)
                for sk, sv in survey_vals.items():
                    if sv and _is_blankish(fields.get(sk)):
                        fields[sk] = sv
                        prov[sk] = {"source": "jir_survey"}
            except Exception as e:
                log.debug("survey fields parse failed: %s", e)

        log.info("⏱ [%.1fs] starting LLM thread", time.time()-start)

        # ════════════════════════════════════════════════════════════════════
        # NEW REPO PIPELINE (opt-in via USE_REPO_PIPELINE=true)
        # Replaces the legacy Haiku batch-extract + single observation call with:
        #   Stage 1  doc_repo.build_repo      — one cached Haiku pass per doc
        #   Stage 2  repo_fill.fill_exact_fields — exact fields, no AI
        #   Stage 3  repo_narrative.generate_narrative — cached Sonnet prose
        # The same document bundle is cached across all calls (≈10% input cost
        # after the first), and narrative is generated per-field instead of one
        # crammed JSON blob. Falls back to the legacy path on any failure.
        # ════════════════════════════════════════════════════════════════════
        # Fire has no legacy path: the repo pipeline is its only extraction.
        _use_repo = (os.getenv("USE_REPO_PIPELINE", "false").lower() == "true"
                     or _fire)
        _repo_ok = False            # fields stage (build_repo + fill) succeeded
        _repo_narr_ok = not include_observation   # narrative stage succeeded
        repo: Dict[str, Any] = {}
        if _use_repo and all_pages:
            try:
                from backend.rag.doc_repo import build_repo, build_loss_context
                from backend.rag.repo_fill import fill_exact_fields
                from backend.rag.repo_narrative import generate_narrative

                t_repo = time.time()
                # `loss_context` is carried for the callers that still read
                # it; the policy-structure pass no longer judges relevance, so
                # it is not an input to any extraction prompt.
                repo = build_repo(all_pages, router, session_id=session_id,
                                  persist=True,
                                  loss_context=build_loss_context(fields),
                                  profile="fire" if _fire else "",
                                  # the explicit Re-Extract re-reads what an earlier
                                  # extraction left incomplete (doc_repo: only those pages)
                                  retry_incomplete=mode == "reextract", ref_no=_ref_no,
                                  file_hashes=_evidence_inventory)
                # How each page was read (digital text vs OCR), for the
                # reconciliation's verification rule. Not persisted: it is a
                # property of this run's page reads.
                from backend.rag.ingestion import sanitize_id as _sid_pk
                repo["_page_kinds"] = _PAGE_KINDS.get(_sid_pk(session_id)) or {}
                # the department whose report these fields are for (not persisted)
                repo["_department"] = str(department or "Engineering").strip() or "Engineering"
                if _pe_v2:
                    _prime_policy_v2(repo, session_id, all_pages, router)
                log.info("⏱ [%.1fs] repo built (%d docs)", time.time()-start,
                         len(repo.get("documents", {})))

                # Stage 2 — exact fields (respect API/cache already in `fields`).
                fields, prov = fill_exact_fields(repo, fields, prov)
                log.info("⏱ [%.1fs] repo exact-fill done: %d fields",
                         time.time()-start, len(fields))

                # Stage 2 finished: the exact fields are in hand whatever
                # happens to the narrative below (P1-I).
                _repo_ok = True
                if _fire:
                    _record_survey_visits(repo, fields, prov)

                # Stage 3 — narrative (only when requested).
                if include_observation:
                    # Fire prints ONE common narrative section (About the
                    # Insured); the Engineering sections would be paid for and
                    # never printed.
                    # A section written from THIS evidence is reused (no call); one
                    # written from earlier evidence is regenerated only where the run
                    # may write narrative, else kept and flagged (precompute_report_assets).
                    from backend.rag.repo_narrative import COMMON_NARRATIVE_KEYS as _cn_all
                    _cn_keys = ("about_the_insured",) if _fire else _cn_all
                    _cn_state = _common_narrative_reuse(fields, prov, _prev_payload, _cn_keys)
                    narr = (generate_narrative(
                        repo, fields, router, sub_type=sub_type,
                        cache_bundle=repo.get("_cache_bundle", ""),
                        only_missing=True,
                        keys={"about_the_insured"} if _fire else None,
                    ) if _narrative_allowed else {"fields": {}, "detailed_observations": {}, "failed": []})
                    _common_narrative_record(fields, prov, _cn_state, narr, _narrative_allowed)
                    # CLAUDE.md §8: a section the provider never completed is named,
                    # never a silent blank (it stays blank; the next run writes it)
                    if narr.get("failed"):
                        from backend.rag.repo_fill import _replace_notes as _rn
                        _rn(fields, "_coverage_notes", ("NARRATIVE_GENERATION_FAILED",), [
                            "NARRATIVE_GENERATION_FAILED: the AI provider did not complete %s - left blank"
                            % ", ".join(narr["failed"])])
                    for k, v in (narr.get("fields") or {}).items():
                        if v:
                            fields[k] = v
                            prov[k] = {"source": "repo_narrative"}
                    _d = dict(narr.get("detailed_observations") or {})
                    for k in ("incident_in_brief", "our_observations", "cause_of_loss"):
                        if not _d.get(k) and str(fields.get(k) or "").strip() and (
                                k in _cn_state["reused"] or k in _cn_state["stale"]):
                            _d[k] = fields[k]          # a reused / kept section is still the observation
                        if _d.get(k):
                            obs[k] = _d[k]
                    obs["paragraphs"] = [v for v in _d.values() if v]
                log.info("⏱ [%.1fs] repo narrative done", time.time()-start)
                _repo_narr_ok = True

            except Exception as e:
                # Only the stage that actually failed is recovered. `_repo_ok`
                # is already True if the exact fields were extracted, so a
                # narrative failure no longer re-runs the whole legacy
                # extraction over every page.
                log.warning("Repo pipeline stage failed (%s) — fields_ok=%s, "
                            "narrative_ok=%s; recovering only what failed",
                            e, _repo_ok, _repo_narr_ok)

        # It runs OUTSIDE the try above on purpose. It used to sit at the end
        # of the narrative block, so a narrative failure skipped it silently —
        # survivable only while the deep extraction pass had already written a
        # verdict on every row. It no longer does (there is ONE judgement, not
        # two), so a case that never reaches this stage has no verdicts at all
        # and fail-closed inclusion empties every provision section.
        _pe_holder = repo          # where the v2 projection's snapshot lives
        if _pe_v2 and not (_use_repo and repo):
            # v2 reads the case's structured policy extraction; without the repo
            # there is nothing to convert. Fail CLOSED — never a v1 policy call.
            from backend.policy_engine import adapter as _pe_ad
            _pe_nr: Dict[str, Any] = {}
            _pe_ad.fail_closed(_pe_nr, fields, prov, RuntimeError(
                "no structured policy extraction (repo pipeline off or not built)"),
                department="Fire" if _fire else "Engineering",
                protected=("website_api", "api", "manual"))
            _pe_holder = _pe_nr
        elif _use_repo and repo and _pe_v2:
            # ── POLICY_ENGINE=v2: THE ONE AUTHORITATIVE POLICY STAGE ────────
            # The policy engine (model -> P9 mapping -> derive -> adapter)
            # REPLACES the v1 relevance classify call below: its P9 mapping is
            # the ONE relevance judgement (one classify-tier call, none when a
            # valid persisted mapping matches the inputs); derivation and the
            # projection make no call; the v1 re-judge never runs beside it.
            try:
                from backend.rag.repo_fill import _apply_policy_structure
                fields.pop("_policy_lists_extracted", None)
                _apply_policy_structure(repo, fields, prov)
                _save_policy_mapping(repo, session_id)
                log.info("⏱ [%.1fs] policy engine v2 applied", time.time()-start)
            except Exception as _e:
                log.warning("policy engine v2 stage failed: %s", _e)
        elif _use_repo and repo:
            # ── POLICY RELEVANCE — THE ONE AUTHORITATIVE STAGE ──────────────
            # The policy structure is extracted without any verdict at all
            # (doc_repo rule 13). This is where, and the only place where, a
            # row is decided against THIS claim — now that the loss, the
            # cause, the affected property and the survey findings are known.
            # A flag-only classify call per policy document, never a
            # re-extraction, and skipped for a document already judged against
            # this same loss context (doc_repo compares the stored hash).
            try:
                from backend.rag.doc_repo import (refresh_policy_relevance,
                                                  build_loss_context,
                                                  build_loss_context_key)
                from backend.rag.repo_fill import _apply_policy_structure
                from backend.llm.router import case_scope as _rj_scope
                _lc2 = build_loss_context(fields)
                _lc2_key = build_loss_context_key(fields)
                # Its own ledger operation: this stage used to be billed under
                # "prefetch" beside unrelated work, which is how a pass that
                # costs whole dollars stayed invisible.
                with _rj_scope(session_id, "rejudge"):
                    _rj_changed = bool(_lc2 and refresh_policy_relevance(
                        repo, _lc2, router, session_id=session_id,
                        context_key=_lc2_key))
                if _rj_changed:
                    # The marker says which lists the STRUCTURED pass
                    # produced. It is cleared BEFORE the rebuild, never after:
                    # popping the freshly written value let the legacy regex
                    # fallback further down re-fill a list the relevance pass
                    # had deliberately emptied.
                    fields.pop("_policy_lists_extracted", None)
                    _apply_policy_structure(repo, fields, prov)
                    log.info("⏱ [%.1fs] policy relevance judged",
                             time.time()-start)
            except Exception as _e:
                log.warning("policy relevance stage skipped: %s", _e)

        def _run_llm(do_fields: bool = True, do_obs: bool = True):
            nonlocal llm_fields, obs
            # 1. AI field extraction (Haiku) — only for fields regex missed
            if do_fields:
                active_schema = [f for f in schema
                                 if has_jir or f.key not in _SURVEY_JIR_KEYS]
                t0 = time.time()
                try: llm_fields = _batch_extract_llm(all_pages, active_schema, fields, router, sub_type)
                except Exception as e: log.warning("LLM batch: %s", e)
                log.info("⏱ batch_llm done in %.1fs → %d fields", time.time()-t0, len(llm_fields))
            # 2. Section 8 observations (Sonnet) — only if JIR/survey doc exists
            if include_observation and do_obs:
                obs_pages = jir_pages if has_jir else []
                t1 = time.time()
                try: obs = _generate_observation(
                        obs_pages, {**fields,**llm_fields}, router, sub_type,
                        session_id=session_id, selected_docs=selected_docs)
                except Exception as e: log.warning("Obs: %s", e)
                log.info("⏱ generate_obs done in %.1fs", time.time()-t1)

        # Run field LLM + observations in a thread. P0-2: no future timeout —
        # the HTTP timeout (OPENAI_TIMEOUT x retries) is the real bound, and a
        # 120s cap threw away results the API call had already been billed for
        # while the executor waited for the thread regardless.
        # Skipped entirely when the repo pipeline already produced results.
        # P1-I: per-stage recovery. Legacy field extraction runs only when the
        # repo produced no fields; legacy observations run only when the
        # narrative stage failed. Neither re-does the other's work.
        # Fire: no legacy re-run around a failed stage (it would read the
        # policy again); a gap stays visible as a gap.
        _need_fields = not _repo_ok and not _fire
        _need_obs = include_observation and not _repo_narr_ok and not _fire and _narrative_allowed
        if _need_fields or _need_obs:
            log.info("legacy recovery: fields=%s observations=%s",
                     _need_fields, _need_obs)
            with ThreadPoolExecutor(max_workers=1) as ex:
                fut = ex.submit(_run_llm, _need_fields, _need_obs)
                try: fut.result()
                except Exception as e: log.warning("LLM thread failed: %s", e)
        log.info("⏱ [%.1fs] LLM thread done", time.time()-start)

        for k,v in llm_fields.items():
            if k not in fields and v:
                c = _clean(v, k)
                if c: fields[k]=c; prov[k]={"source":"batch_llm"}

        # Re-clean appointed_by after LLM merge (LLM may return badly formatted name)
        appt = fields.get("appointed_by", "")
        # Filter known junk from policy/intimation boilerplate
        JUNK_WORDS = ["forfeiture", "premium", "exclusion", "infectious", "corona",
                       "policyholder", "declaration", "subject matter"]
        if appt and any(j in appt.lower() for j in JUNK_WORDS):
            fields.pop("appointed_by", None)
            appt = ""
        if appt and ("@" in appt or "/" in appt or len(appt.split()) > 5):
            normalized = _normalize_appointed_by(appt, "\n".join(t for _, _, t in all_pages))
            if normalized:
                fields["appointed_by"] = normalized

        # Normalize email case (fix Hunny.Gupta → hunny.gupta)
        appt = fields.get("appointed_by", "")
        if appt:
            fields["appointed_by"] = _normalize_email_case(appt)

        # Extract AKG Ref No from intimation email or JIR
        if not fields.get("akg_ref"):
            full = "\n".join(t for _,_,t in all_pages)
            rm = re.search(
                r"(?:Our\s*)?(?:AKG\s*)?Ref\.?\s*(?:No\.?)?\s*[:\-]?\s*"
                r"(AKG[/\\](?:[A-Z]{2}[/\\])?\d{2}[-]\d{2}[/\\]\d{3,5})",
                full, re.I)
            if rm:
                fields["akg_ref"] = rm.group(1).replace("\\", "/")
            else:
                rm2 = re.search(
                    r"(?:AKG\s*)?Ref\.?\s*(?:No\.?)?\s*[:\-]?\s*"
                    r"((?:[A-Z]{2}[/\\])?\d{2}[-]\d{2}[/\\]\d{3,5})",
                    full, re.I)
                if rm2:
                    val = rm2.group(1).replace("\\", "/").lstrip("/")
                    fields["akg_ref"] = f"AKG/{val}" if not val.upper().startswith("AKG") else val

        # Extract insurer claim number (not email thread ref)
        if _is_blankish(fields.get("insurer_claim_no")):
            _extract_insurer_claim_no(full_text, fields)
            if not _is_blankish(fields.get("insurer_claim_no")):
                prov["insurer_claim_no"] = {"source": "claim_correspondence"}

        # S-1/P-3 fallback: the legacy AI excess extraction was deferred above
        # because the repo policy pipeline was expected to supply the value.
        # Run it now ONLY if that value is genuinely absent — a repo run that
        # produced the excess never pays for this, and a repo failure elsewhere
        # in the case does not trigger it either.
        # POLICY_ENGINE=v2: none of the v1 excess writers below runs — a blank
        # excess from the engine is "requires confirmation", never a hole.
        # The repo's excess decision (repo_fill.project_excess) is final: a blank
        # policy_excess then means "requires confirmation", never a hole to fill
        # with every clause or a picked one (and never a paid call to do so).
        _repo_excess = fields.get("_excess_decision") == "repo"
        if (_defer_excess and not _fire and not _pe_v2 and not _repo_excess
                and _is_blankish(fields.get("policy_excess"))):
            log.info("policy_excess not supplied by the repo pipeline — "
                     "running the legacy excess extraction as a fallback")
            _ai_policy_excess(fields, all_pages)
            _derive_deductible_excess(fields)

        # Smart policy excess selection (handles multi-tier excess tables)
        if not _fire and not _pe_v2 and not _repo_excess and _is_blankish(fields.get("policy_excess")):
            from backend.llm.router import get_router
            smart_excess = _smart_excess_selection(full_text, fields, get_router())
            if smart_excess:
                fields["policy_excess"] = smart_excess
                prov["policy_excess"] = {"source": "smart_excess"}

        # Resolve full address across all location fields
        _resolve_full_address(fields, all_pages)

        # Validate date_of_appointment — reject if before date_of_loss or
        # >6 months after (likely hallucinated or pulled from unrelated date)
        try:
            fields = _validate_date_of_appointment(fields)
        except Exception as e:
            log.debug("date_of_appointment validation skipped: %s", e)

        # Liability mapping: when deductible is blank but policy excess exists, pick the applicable one
        if (not _pe_v2 and not _repo_excess and _is_blankish(fields.get("deductible_excess"))
                and not _is_blankish(fields.get("policy_excess"))):
            pe = fields.get("policy_excess", "")
            if "•" in pe or "➤" in pe:
                # Multiple bullets — pick first material damage / general one
                bullets = [b.strip().lstrip("•➤ ").strip() for b in re.split(r"[•➤]", pe) if b.strip()]
                fields["deductible_excess"] = bullets[0] if bullets else pe
            else:
                fields["deductible_excess"] = pe

        # Survey place cleanup: reject placeholder text and fall back to location fields.
        pl = _gc(fields.get("place_held_at", ""))
        if pl and re.search(r"occurrence\s*of\s*loss|statement\s*of|eyewitness|estimate\s*of\s*material", pl, re.I):
            fields.pop("place_held_at", None)
        if _is_blankish(fields.get("place_held_at")):
            fb_place = _gc(fields.get("location_of_loss", "") or fields.get("solar_risk_location", ""))
            if fb_place:
                fields["place_held_at"] = fb_place

        # Is It Different Than Intended: compare place_held_at vs risk location
        place_at = (fields.get("place_held_at", "") or "").strip().lower()
        risk_loc_compare = (fields.get("solar_risk_location", "") or fields.get("wtg_location", "") or fields.get("erection_project_location", "") or "").strip().lower()
        if not risk_loc_compare:
            risk_loc_compare = (fields.get("location_of_loss", "") or "").strip().lower()
        if place_at and risk_loc_compare:
            # Addresses are never written identically (OCR noise, abbreviations,
            # word order), so the old substring test called every real case
            # "different". Fuzzy PIN + token comparison decides it instead.
            from backend.rag.loc_match import location_match as _loc_match
            _same, _score, _why = _loc_match(place_at, risk_loc_compare)
            fields["is_different_than_intended"] = "No" if _same else "Yes"
            fields["_loc_match_reason"] = _why
        elif not fields.get("is_different_than_intended"):
            fields["is_different_than_intended"] = "No"

        # Reason for delay: default to "No" if not found
        if _is_blankish(fields.get("reason_of_delay")):
            fields["reason_of_delay"] = "No"

        # EAR/CAR project-stage awareness: if this is an Erection All Risks policy,
        # the project is still being built — commissioning hasn't happened.
        # Set sensible defaults instead of leaving fields empty.
        pol_type_low = (fields.get("type_of_policy", "") or "").lower()
        _is_erection_policy = any(kw in pol_type_low for kw in [
            "erection all risk", "ear", "contractors all risk", "car",
            "construction all risk"
        ])
        if _is_erection_policy:
            # For solar/wind/erection projects under construction
            # The policy product alone does not establish commissioning status.

            # Direct regex extraction of "Site of Erection" from policy text
            # (EAR policies use this label; the field is what the user wants as Risk Location)
            _site_of_erection = ""
            _site_m = re.search(
                r"Site\s+of\s+Erection\s*[:\-]?\s*([^\n]{5,200})",
                full_text, re.I)
            if _site_m:
                _site_of_erection = _site_m.group(1).strip(" .,-")
                # Clean trailing junk like "Nature of Project" if matched too greedy
                _site_of_erection = re.sub(
                    r"\s*(?:Nature\s+of\s+Project|Project\s+Period|Policy\s+Period).*$",
                    "", _site_of_erection, flags=re.I).strip()

            # Risk Location: try Site of Erection first, then fall back
            for rkey in ("solar_risk_location", "wtg_location"):
                if _is_blankish(fields.get(rkey)):
                    fallback_loc = (_site_of_erection or fields.get("erection_project_location") or "")
                    if fallback_loc.strip():
                        fields[rkey] = fallback_loc.strip()

            # Also populate erection_project_location if blank
            if _is_blankish(fields.get("erection_project_location")) and _site_of_erection:
                fields["erection_project_location"] = _site_of_erection


        # Merge observations
        for sk in ("incident_in_brief","our_observations","cause_of_loss"):
            val = obs.get(sk,"")
            if val and not fields.get(sk): fields[sk]=val
        
        # Map our_observations → observation_and_findings (report builder UI key)
        if _is_blankish(fields.get("observation_and_findings")):
            v_obs = obs.get("our_observations", "") or fields.get("our_observations", "")
            if v_obs:
                fields["observation_and_findings"] = v_obs

        # Prepend JIR's literal short cause to the Section 7 cause_of_loss paragraph,
        # so phrases like "Theft - Under Investigation" from the JIR are not lost
        # inside the LLM's longer narrative.
        # v20: cause_of_loss is now ONE flowing paragraph (no bullets), so we
        # weave the short cause into the prose rather than prepending as a bullet.
        short_cause = (fields.get("cause_of_loss_short") or "").strip()
        long_cause  = (fields.get("cause_of_loss") or "").strip()
        if short_cause:
            sc_lower = short_cause.lower()
            if not long_cause:
                # Set stub — consolidated AI call will polish into full paragraph
                fields["cause_of_loss"] = (
                    f"As per the Joint Inspection Report, the cause of loss is "
                    f"recorded as {short_cause}. Detailed root-cause determination "
                    f"is subject to further investigation, document verification, "
                    f"and corroboration through physical evidence at the loss site."
                )
            elif sc_lower not in long_cause.lower():
                # Weave short cause into the prose (paragraph form)
                if long_cause.lstrip().startswith(("➤", "•", "*", "-")):
                    # Legacy bullet output — flatten to prose then prepend
                    flat = re.sub(r"^\s*[➤•*\-]\s*", "", long_cause, flags=re.M)
                    flat = re.sub(r"\n+", " ", flat).strip()
                    fields["cause_of_loss"] = (
                        f"As per the Joint Inspection Report, the cause of loss is "
                        f"recorded as {short_cause}. {flat}"
                    )
                else:
                    fields["cause_of_loss"] = (
                        f"As per the Joint Inspection Report, the cause of loss is "
                        f"recorded as {short_cause}. {long_cause}"
                    )

        # Clear ONLY survey-specific metadata fields if no JIR/MOM document found
        # But NEVER clear observation content (incident_in_brief, our_observations, cause_of_loss)
        # — AI should generate these from ANY available documents
        _SURVEY_JIR_FIELDS = {
            "date_of_survey", "held_in_presence_of", "place_held_at",
            "is_different_than_intended", "reason_of_delay"
        }
        has_survey_doc = _has_survey_document(session_id, selected_docs, kinds=_kinds)
        if not has_survey_doc:
            for jf in _SURVEY_JIR_FIELDS:
                # Only clear if also not from API
                if jf not in _api_fields:
                    fields.pop(jf, None)
            # DO NOT clear observations — AI can generate from any documents
            log.info("No JIR/MOM uploaded — survey particulars + observations left blank")
        else:
            # If JIR/MOM exists, try to extract survey particulars from it
            survey_pages = _get_survey_pages(session_id, selected_docs, kinds=_kinds)
            if survey_pages:
                sp_text = "\n\n".join(t for _,_,t in survey_pages)
                svals = _parse_survey_fields(sp_text)
                for sk, sv in svals.items():
                    if _is_blankish(fields.get(sk)) and sv:
                        fields[sk] = sv
            log.info("JIR/MOM found — survey particulars + observations populated")

        # ── FIX INTIMATED LOSS: read from JIR "Estimate of Material Damage" ──
        if _is_blankish(fields.get("md_intimated_loss")):
            for fn, pn, tx in all_pages:
                m = re.search(
                    r"Estimate\s*of\s*(?:Material\s*Damage|Machinery\s*Loss)\s*[:\-]?\s*"
                    r"(?:Approx\.?\s*)?(?:Rs\.?|INR|₹)?\s*(\d[\d\s,\.]*(?:Crore|Cr|Lakh|Lac|Lacs|lakhs|[\d,]{6,}))",
                    tx, re.I)
                if m:
                    raw_amt = m.group(1).strip()
                    fields["md_intimated_loss"] = f"MD – INR. {raw_amt}/-"
                    prov["md_intimated_loss"] = {"source": "jir_estimate"}
                    break

        # Set hardcoded default values for standard ILA fields
        _set_hardcoded_defaults(fields)

        # ── BUILD "Insured's Claim" text from intimated loss + affected item/cause ──
        # Format: "Insured have claimed an amount of INR X against loss of Y.
        #          However, their final claim bill along with supporting records are yet to be submitted."
        if _is_blankish(fields.get("insured_claim")):
            # An initial ESTIMATE and a later CLAIM BILL are different business
            # values (see repo_fill._FIELD_MAP) and neither overwrites the
            # other. THIS field is the ESTIMATED LOSS: it states the amount the
            # insured put on the loss at intimation, which is what the website
            # API's estimatedLoss carries into md_intimated_loss. A later claim
            # bill has its own field and its own place (the Regarding line
            # quotes the current claimed amount) and is NEVER substituted here.
            _bill_raw = (fields.get("claim_bill_amount", "") or "").strip()
            md_loss_raw = (fields.get("md_intimated_loss", "") or "").strip()
            # Clean MD loss: extract just the amount portion
            md_amt_clean = ""
            if md_loss_raw:
                # Match: "MD – INR. 43,00,000/-" or "INR 43 Lakhs" or "43,00,000.00"
                # A figure, not a fragment: at least three digits unless a
                # scale word follows it, so "... within 14 days ..." in a prose
                # value can never be quoted as the amount claimed.
                _m_amt = re.search(
                    r"(?:MD[\s\-–]*)?(?:INR\.?|Rs\.?|₹)?\s*"
                    r"(\d[\d,]{2,}(?:\.\d+)?|\d+(?:\.\d+)?(?=\s*(?:Lakhs?|Lacs?|Crore|Cr\.?)\b))"
                    r"\s*(Lakhs?|Lacs?|Crore|Cr\.?)?", md_loss_raw, re.I)
                if _m_amt:
                    num = _m_amt.group(1).strip()
                    # A whole-rupee figure prints as rupees. The API supplies
                    # estimatedLoss with two zero decimals; paise are kept
                    # whenever they are not zero.
                    num = re.sub(r"\.00$", "", num)
                    unit = (_m_amt.group(2) or "").strip()
                    if unit:
                        md_amt_clean = f"INR {num} {unit}"
                    else:
                        md_amt_clean = f"INR {num}"
            # Best affected item description: cause_of_loss_short > affected_item_name
            cause_brief = (fields.get("cause_of_loss_short", "") or 
                          fields.get("cause_of_loss_brief", "") or "")
            aff_for_claim = cause_brief or (fields.get("affected_item_name", "") or "")
            # Reject garbage affected names for claim text
            if aff_for_claim and ("apologize" in aff_for_claim.lower() or 
                                   "pages shown" in aff_for_claim.lower() or
                                   "header information" in aff_for_claim.lower()):
                aff_for_claim = ""
            
            _pending = ("" if _bill_raw else
                        " However, their final claim bill along with supporting "
                        "records are yet to be submitted.")
            if md_amt_clean and aff_for_claim:
                fields["insured_claim"] = (
                    f"The insured intimated a loss of {md_amt_clean} against loss of {aff_for_claim}."
                    + _pending
                )
            elif md_amt_clean:
                fields["insured_claim"] = (
                    f"The insured intimated a loss of {md_amt_clean}." + _pending
                )
            else:
                fields["insured_claim"] = (
                    "Insured's final claim bill along with supporting records are yet to be submitted."
                )

        # ── CONSOLIDATED RICH-CONTENT FALLBACK (one call for what is missing) ──
        # Fills, ONLY when the repo narrative did not: preamble, about_the_insured,
        # nature_extent_of_damage, affected_item_name, item_description,
        # observation_and_findings; and polishes cause_of_loss if it is a stub.
        # With the repo pipeline healthy there is nothing left to ask and no call
        # is made at all. Regarding is NOT in this list: it is composed
        # deterministically at render time (api/report._compose_regarding_v2).

        _needs_preamble = _is_blankish(fields.get("preamble"))
        # `_regarding_line` is NOT requested any more, and nothing reads it.
        # The Regarding block is composed deterministically from the extracted
        # fields by api/report._compose_regarding_v2 — both renderers call it,
        # and the Report Builder is seeded from the same composer's output
        # (`_regarding_full`). Asking the model for a lead sentence nobody
        # prints cost ONE deep call on every prefetch, for a field whose only
        # remaining role was to be overwritten. The other units below are real
        # fallbacks: they fire only when the repo narrative did not fill them.
        _needs_regarding = False
        _needs_about = _is_blankish(fields.get("about_the_insured"))
        _needs_ned = _is_blankish(fields.get("nature_extent_of_damage"))
        _aff_name = fields.get("affected_item_name", "")
        _needs_affected = (_is_blankish(_aff_name) or
                          _aff_name.startswith("Provided always") or
                          "apologize" in _aff_name.lower() or
                          "pages shown" in _aff_name.lower() or
                          "header information" in _aff_name.lower())
        # v19: item_description is its own concern — fill it independently.
        # Previously it only got filled when _needs_affected was True,
        # meaning if AI extracted affected_item_name fine the description
        # was never asked. Now we ask whenever the description is blank.
        _existing_item_desc = (fields.get("item_description", "") or "").strip()
        _needs_item_desc = (_is_blankish(_existing_item_desc) or
                            "apologize" in _existing_item_desc.lower() or
                            len(_existing_item_desc) < 40)
        _needs_observation = _is_blankish(fields.get("observation_and_findings"))
        _existing_cause = (fields.get("cause_of_loss", "") or "").strip()
        _needs_cause_polish = (
            _existing_cause.startswith("➤ Cause of loss as per JIR:") and
            len(_existing_cause) < 250
        )

        # (a paid call: never on a run that may not write narrative -- precompute_report_assets)
        if not _fire and _narrative_allowed and any([_needs_preamble, _needs_regarding, _needs_about, _needs_ned,
                _needs_affected, _needs_item_desc, _needs_observation, _needs_cause_polish]):
            try:
                # v23: SMART CONTEXT ROUTING — same 18K budget, RIGHT pages
                # JIR/FIR/Statement → observations/incident/cause
                # Intimation → appointment, claim context
                # Policy → preamble (dates only, NOT schedule details)
                _all_ctx_parts = []
                # C-2: this call is sized to what it is actually being asked
                # for. When the repo pipeline succeeded, everything here is
                # already written except `_regarding_line`, so the old fixed
                # 18,000-char context + 6,000-token budget bought one sentence
                # at the price of eight. Each still-needed field gets its own
                # slice; the floor keeps a single-field request usable.
                _n_needed = sum([_needs_preamble, _needs_regarding, _needs_about,
                                 _needs_ned, _needs_affected, _needs_item_desc,
                                 _needs_observation, _needs_cause_polish])
                _ctx_budget = max(4000, min(18000, 2400 * max(1, _n_needed)))

                # Phase 1: JIR/survey/FIR/statement pages FIRST (highest value)
                _survey_kws = ("jir", "joint", "inspection", "mom", "minutes", "survey",
                               "fir", "police", "complaint", "statement", "eyewitness")
                _survey_pages_ctx = [(fn, pn, tx) for fn, pn, tx in all_pages
                                     if any(k in fn.lower() for k in _survey_kws)]
                if not _survey_pages_ctx:
                    for fn, pn, tx in all_pages:
                        _sc = sum([
                            bool(re.search(r"date\s*of\s*survey|held\s*in\s*presence", tx[:2000], re.I)),
                            bool(re.search(r"cause\s*of\s*loss|occurrence\s*of\s*loss", tx[:2000], re.I)),
                            bool(re.search(r"OBSERVATIONS?\s*(?:&|AND)\s*FINDINGS?", tx[:2000], re.I)),
                            bool(re.search(r"first\s*information|police\s*station|e-?complaint", tx[:2000], re.I)),
                        ])
                        if _sc >= 1:
                            _survey_pages_ctx.append((fn, pn, tx))
                for fn, pn, tx in _survey_pages_ctx[:12]:
                    s = tx[:2500].strip()
                    if s and _ctx_budget > 0:
                        _all_ctx_parts.append(f"[{fn} p{pn}]\n{s}")
                        _ctx_budget -= len(s)

                # Phase 2: Intimation
                _intim_ctx = [(fn, pn, tx) for fn, pn, tx in all_pages
                              if any(k in fn.lower() for k in ("intim", "mail", "email", "appoint"))]
                for fn, pn, tx in _intim_ctx[:5]:
                    s = tx[:1500].strip()
                    if s and _ctx_budget > 0 and not any(s[:80] in p for p in _all_ctx_parts):
                        _all_ctx_parts.append(f"[{fn} p{pn}]\n{s}")
                        _ctx_budget -= len(s)

                # Phase 3: Policy first 2 pages only (for preamble dates)
                _pol_ctx = [(fn, pn, tx) for fn, pn, tx in all_pages
                            if any(k in fn.lower() for k in ("policy", "schedule", "ear", "iar"))
                            or re.search(r"policy\s*no|sum\s*insured", tx[:1500], re.I)]
                for fn, pn, tx in _pol_ctx[:2]:
                    s = tx[:1000].strip()
                    if s and _ctx_budget > 0 and not any(s[:80] in p for p in _all_ctx_parts):
                        _all_ctx_parts.append(f"[{fn} p{pn}]\n{s}")
                        _ctx_budget -= len(s)

                # Phase 4: Fill remaining budget
                for fn, pn, tx in all_pages:
                    if _ctx_budget <= 0: break
                    s = tx[:800].strip()
                    if s and not any(s[:80] in p for p in _all_ctx_parts):
                        _all_ctx_parts.append(f"[{fn} p{pn}]\n{s}")
                        _ctx_budget -= len(s)

                _doc_context = "\n\n".join(_all_ctx_parts)

                # Extract key facts already known
                ins_name = (fields.get("insurer", "") or "").split("\n")[0].strip()
                insured_n = (fields.get("insured", "") or "").split("\n")[0].strip()
                insured_full = (fields.get("insured", "") or "").replace("\n", ", ").strip()
                pol_type = (fields.get("type_of_policy", "") or "").strip()
                pol_no = (fields.get("policy_no", "") or "").strip()
                dol = (fields.get("date_of_loss", "") or "").strip()
                dos = (fields.get("date_of_survey", "") or "").strip()
                doa = (fields.get("date_of_appointment", "") or "").strip()
                loc = (fields.get("location_of_loss", "") or "").strip()
                cause_short = (fields.get("cause_of_loss_short", "") or fields.get("cause_of_loss_brief", "") or "").strip()
                md_amt = (fields.get("md_intimated_loss", "") or "").strip()
                capacity = (fields.get("solar_project_capacity", "") or fields.get("wtg_total_capacity", "") or "").strip()
                biz = (fields.get("solar_insured_business", "") or fields.get("wtg_insured_business", "") or "").strip()

                # Build the request list — only ask for what's needed (saves tokens)
                _requested = []
                if _needs_regarding:
                    _requested.append('''"regarding": "A concise identification sentence: loss/damage to the affected property due to the supported cause, on the recorded date DD-MM-YYYY. Cause is never an item. No address or policy particulars here; resolved contract wording is composed deterministically."''')
                if _needs_preamble:
                    rt_name = "Final Survey Report (FSR)" if report_type == "FSR" else "Immediate Loss Advice (ILA)"
                    _requested.append(f'''"preamble": "Concise context prose for this {rt_name}, only from recorded survey and loss facts. No word or sentence quota, no invented actions or verification status. Do not repeat the standard appointment paragraph or add a closing submission line. Policy particulars remain in their table."''')
                if _needs_about:
                    _requested.append('''"about_the_insured": "Concise prose about who the insured is and their documented business. Never infer business from project classification, installation or peril. No project details, capacities, inventory, policy terms or marketing language. No length quota."''')
                if _needs_affected:
                    _requested.append('''"affected_item_name": "Identify the PHYSICAL EQUIPMENT/ITEM that was damaged — NOT the cause/incident description. Format: [quantity]x [make if known] [item type] [location/identifier if known]. Examples: 1x ABB 1 MW Solar Inverter (Block-4, Inverter-3) or 3037x Solar PV Modules or 5736m of 4 Sq.mm DC Cable. WRONG examples (DO NOT do this): Heavy smoke observed from Inverter (this is the incident, not the item) or Theft - Under Investigation (this is the cause). The item is what physically got damaged. Max 100 characters. Single line. No apology."''')
                if _needs_item_desc:
                    _requested.append('''"item_description": "Concise supported description of the affected property and its condition. Preserve genuine technical identities and findings. Item-by-item specifications and quantities remain in the Affected Items table. Do not repeat the occurrence or cause. No point or sentence quota."''')
                if _needs_ned:
                    _requested.append('''"nature_extent_of_damage": "Concise prose on affected property and supported condition/extent, including repairability only when supported. Preserve uncertainty. Keep specifications, quantities and monetary estimates in their structured tables; do not repeat incident, cause or inspection chronology. No length quota."''')
                if _needs_observation:
                    _requested.append('''"observation_and_findings": "Complete meaningful points, one distinct supported survey finding per point, only as many as the evidence requires. Preserve measurements, tests, security and verification status with correct reported/observed attribution. No inventory, policy schedule details, repetition or forced count."''')
                if _needs_cause_polish:
                    _requested.append('''"cause_of_loss": "Concise prose explaining the supported cause and mechanism, physical evidence and actual uncertainty. No sentence/word quota, invented contributing factors, policy coverage conclusion or forced transitions. Never turn suspected or reported cause into an established finding."''')

                if _requested:
                    _request_block = ",\n".join(_requested)

                    # v23-final-v4: System prompt with exact-data + LABEL VARIATION hints
                    # Option C — same AI calls, just smarter prompts that catch label variations
                    from backend.rag.narrative_quality import WRITING_CONTRACT
                    _sys = (
                        WRITING_CONTRACT + "\n"
                        f"You are a senior IRDA-certified insurance surveyor writing a "
                        f"{('Final Survey Report' if report_type == 'FSR' else 'Immediate Loss Advice')} "
                        f"for a {sub_type} claim. "
                        f"CRITICAL: Extract EXACT figures, quantities, measurements, item names VERBATIM from documents. "
                        f"Never round, approximate, or summarize numbers — use the EXACT values stated in documents. "
                        f"If JIR says '5970 metres' write '5970 metres' not '5.97 km' or 'approximately 6 km'. "
                        f"If documents list specific item types (Male MC4 connectors, Female MC4 connectors, conduit pipes) "
                        f"keep ALL identities and exact quantities in the appropriate structured table. "
                        f"If a document is an e-complaint, call it 'e-complaint' not 'FIR'. "
                        f"If documents conflict, retain the sourced values or unresolved status; never choose a winner. "
                        f"LABEL VARIATIONS: The insured may be called 'Insured', 'Principal', 'Assured', "
                        f"'Insured/Assured', 'Name of Policyholder', 'Name of Insured', or 'Contractor' depending on policy type. "
                        f"The risk location may be called 'Site of Erection', 'Risk Location', 'Risk Location Address', "
                        f"'Site of Risk', 'Premises Address', 'Insured Premises', or 'Location of Risk'. "
                        f"The insurer may be called 'Insurer', 'Insurance Company', or 'Underwriter'. "
                        f"When extracting names/addresses, search ALL these label variations. "
                        f"NEVER apologize. NEVER include GST/PAN/CIN/phone numbers/person full names. "
                        f"Use designations only. Preserve reported versus observed attribution. Dates DD-MM-YYYY. "
                        f"NEVER put policy schedule details in preamble or observations."
                    )

                    _consolidated_prompt = f"""Extract specifics from documents. Use KNOWN FACTS, don't contradict.

KNOWN FACTS:
Insurer: {ins_name} | Insured: {insured_full}
Policy: {pol_type} No. {pol_no} | Loss: {dol} at {loc}
Survey: {dos} | Appointment: {doa} | Cause: {cause_short}
Capacity: {capacity} | Business: {biz} | Estimated Loss: {md_amt}

DOCUMENTS:
{_doc_context}

Return STRICT JSON only:
{{
{_request_block}
}}"""

                    from backend.llm.router import call_with_completion
                    _consolidated_outcome = call_with_completion(
                        router, "complete", _consolidated_prompt, task="deep",
                        max_tokens=max(900, min(6000, 750 * len(_requested))),
                        system=_sys,
                    )
                    
                    # Use robust parser that recovers ALL keys even if JSON is malformed
                    _expected_keys = [
                        "regarding", "preamble", "about_the_insured",
                        "affected_item_name", "item_description",
                        "nature_extent_of_damage", "observation_and_findings",
                        "cause_of_loss",
                    ]
                    _parsed_result = _robust_json_parse(
                        _consolidated_outcome.text, _expected_keys)
                    if _consolidated_outcome.complete and _parsed_result.complete:
                        parsed = dict(_parsed_result.data)
                    else:
                        parsed = {}
                        log.warning("consolidated report fields incomplete; "
                                    "decomposing %d requested unit(s)", len(_requested))
                        for _spec in _requested:
                            SR.fail("STRICT_CONSOLIDATED_EXTRACTION_INCOMPLETE")
                            _km = re.match(r'\s*"([^"]+)"\s*:', _spec)
                            if not _km:
                                continue
                            _key = _km.group(1)
                            _unit_prompt = f"""Extract one report field from the documents.
Use known facts only and return ONLY this valid JSON object:
{{{_spec}}}

DOCUMENTS:
{_doc_context}

JSON:"""
                            _unit = call_with_completion(
                                router, "complete", _unit_prompt, task="deep",
                                max_tokens=1200, system=_sys)
                            _unit_parsed = _robust_json_parse(_unit.text, [_key])
                            if (_unit.complete and _unit_parsed.complete
                                    and _key in _unit_parsed.data):
                                parsed[_key] = _unit_parsed.data[_key]
                            else:
                                log.warning("consolidated field %s remains INCOMPLETE", _key)

                    # Apply each generated field — apology filter applied later in post-processing
                    if isinstance(parsed, dict):
                        if _needs_preamble and parsed.get("preamble"):
                            val = _strip_md(str(parsed["preamble"])).strip()
                            if val and len(val) > 80 and "apologize" not in val.lower():
                                fields["preamble"] = val

                        if _needs_about and parsed.get("about_the_insured"):
                            val = _strip_md(str(parsed["about_the_insured"])).strip()
                            if val and len(val) > 30 and "apologize" not in val.lower():
                                fields["about_the_insured"] = val

                        if _needs_affected:
                            if parsed.get("affected_item_name"):
                                val = _strip_md(str(parsed["affected_item_name"])).strip()
                                if val and len(val) > 3 and len(val) < 250 and "apologize" not in val.lower():
                                    fields["affected_item_name"] = val
                        if _needs_item_desc and parsed.get("item_description"):
                            val = _strip_md(str(parsed["item_description"])).strip()
                            val = re.sub(r'➤\s*➤', '➤', val)
                            if val and len(val) > 20 and "apologize" not in val.lower():
                                fields["item_description"] = val

                        if _needs_ned and parsed.get("nature_extent_of_damage"):
                            val = _strip_md(str(parsed["nature_extent_of_damage"])).strip()
                            if val and len(val) > 50 and "apologize" not in val.lower():
                                fields["nature_extent_of_damage"] = val

                        if _needs_observation and parsed.get("observation_and_findings"):
                            val = _strip_md(str(parsed["observation_and_findings"])).strip()
                            val = re.sub(r'➤\s*➤', '➤', val)
                            if val and len(val) > 50 and "apologize" not in val.lower():
                                fields["observation_and_findings"] = val

                        if _needs_cause_polish and parsed.get("cause_of_loss"):
                            val = _strip_md(str(parsed["cause_of_loss"])).strip()
                            val = re.sub(r'➤\s*➤', '➤', val)
                            # v20: cause_of_loss must be a flowing paragraph (no bullets).
                            # If the AI ignored the prompt and returned bullets anyway,
                            # flatten them: strip ➤/•/-/* markers, collapse newlines.
                            if val.count("➤") >= 1 or val.lstrip().startswith(("•", "*", "-")):
                                # Remove bullet markers
                                _flat = re.sub(r"^\s*[➤•*\-]\s*", "", val, flags=re.M)
                                # Join lines with spaces; preserve sentence boundaries
                                _flat = re.sub(r"\n+", " ", _flat)
                                # Collapse multiple spaces
                                _flat = re.sub(r"\s{2,}", " ", _flat).strip()
                                val = _flat
                            if val and len(val) > 50 and "apologize" not in val.lower():
                                fields["cause_of_loss"] = val
            except Exception as e:
                log.warning("Consolidated rich-content generation failed: %s", e)

        # affected_item_name stays blank when nothing names the damaged property:
        # the cause ("Due to flood.") is never written there (Regarding / item cell)



        # ── GLOBAL POST-PROCESSING FIXES ─────────────────────────────────────

        # Fix 0: Remove AI apology/refusal garbage text from ALL fields
        _APOLOGY_PATTERNS = [
            r"I\s+apologize[^.]*\.",
            r"I'm\s+sorry[^.]*\.",
            r"(?:the\s+)?documents?\s+provided\s+appear\s+to\s+be\s+header[^.]*\.",
            r"(?:I\s+would\s+need|Could\s+you\s+please\s+provide)[^.]*\.",
            r"(?:To\s+identify\s+the\s+damaged|These\s+pages\s+contain\s+only)[^.]*\.",
            r"(?:The\s+actual\s+claim\s+details|Itemized\s+schedules|Incident\s+reports)[^.]*\.",
            r"Pages\s+containing\s+the\s+substantive[^.]*\.",
            r"The\s+pages\s+shown\s*\([^)]*\)\s*only\s+contain[^.]*\.",
            r"To\s+complete\s+this\s+task[^.]*\.",
            r"(?:The\s+claims\s+section|Damage\s+assessment\s+details|Loss\s+descriptions|Item\s+schedules)[^.]*",
            r"only\s+contain\s+header\s+information[^.]*\.",
            r"company\s+contact\s+information\s+from[^.]*\.",
        ]
        _apology_re = re.compile("|".join(_APOLOGY_PATTERNS), re.I | re.DOTALL)
        for k in list(fields.keys()):
            v = fields.get(k, "")
            if isinstance(v, str) and ("apologize" in v.lower() or "documents provided appear" in v.lower() 
                                        or "header/footer pages" in v.lower() or "Could you please provide" in v
                                        or "pages shown" in v.lower() or "header information" in v.lower()
                                        or "To complete this task" in v):
                cleaned = _apology_re.sub("", v).strip()
                # Remove any leftover fragments
                cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
                if cleaned and len(cleaned) > 10:
                    fields[k] = cleaned
                else:
                    # Entire value was garbage — remove the field
                    del fields[k]

        # Fix 0b: Replace ₹ symbol with INR (₹ gets garbled in PDF)
        for k in list(fields.keys()):
            v = fields.get(k, "")
            if isinstance(v, str) and "₹" in v:
                fields[k] = v.replace("₹", "INR ")

        # Fix 0c: Replace ■ symbol (garbled rupee) with INR
        for k in list(fields.keys()):
            v = fields.get(k, "")
            if isinstance(v, str) and "■" in v:
                fields[k] = v.replace("■", "INR ")

        # Fix 0d: Reason of Delay — default to "No" if empty
        if _is_blankish(fields.get("reason_of_delay")):
            fields["reason_of_delay"] = "No"

        # Fix 0e: FSR-specific fields should NEVER be AI-populated — they are user-only
        # Clear any garbage that AI extraction might have put into these keys
        _FSR_USER_ONLY_KEYS = {
            "fsr_adequacy_of_si", "fsr_claim_quantity", "fsr_claim_rates",
            "fsr_claim_depreciation", "fsr_claim_salvage", "fsr_claim_under_insurance",
            "fsr_claim_excess", "fsr_uw_damage_section", "fsr_uw_liability_amount",
            "fsr_breach_warranty",
        }
        for fk in _FSR_USER_ONLY_KEYS:
            fv = fields.get(fk, "")
            if fv and isinstance(fv, str):
                # If the value looks like AI-generated text (contains preamble/survey language),
                # it was incorrectly populated — clear it
                if any(kw in fv.lower() for kw in [
                    "pursuant to", "we contacted", "physical inspection",
                    "loss advice", "survey report", "insured and carried",
                    "recorded statement", "photographs", "discussions held",
                ]):
                    del fields[fk]

        # Fix 1: Normalize ALL date fields to DD.MM.YYYY format
        _DATE_FIELDS = {"date_of_loss", "date_of_appointment", "date_of_survey",
                        "solar_commissioning_date", "wtg_commissioning_date"}
        for dk in _DATE_FIELDS:
            dv = fields.get(dk, "")
            if dv and dv.strip():
                # Convert YYYY-MM-DD → DD.MM.YYYY
                dm = re.match(r"(\d{4})-(\d{2})-(\d{2})", dv.strip())
                if dm:
                    fields[dk] = f"{dm.group(3)}.{dm.group(2)}.{dm.group(1)}"
                    continue
                # Convert DD/MM/YYYY or DD-MM-YYYY → DD.MM.YYYY
                dm2 = re.match(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", dv.strip())
                if dm2:
                    fields[dk] = f"{dm2.group(1).zfill(2)}.{dm2.group(2).zfill(2)}.{dm2.group(3)}"
                    continue
                # Convert "DD Mon YYYY" or "DD-Mon-YYYY" → DD.MM.YYYY
                dm3 = re.match(r"(\d{1,2})[\s\-]([A-Za-z]{3,9})[\s\-,]+(\d{4})", dv.strip())
                if dm3:
                    _months = {"jan":"01","feb":"02","mar":"03","apr":"04","may":"05","jun":"06",
                               "jul":"07","aug":"08","sep":"09","oct":"10","nov":"11","dec":"12"}
                    mn = _months.get(dm3.group(2).lower()[:3], "")
                    if mn:
                        fields[dk] = f"{dm3.group(1).zfill(2)}.{mn}.{dm3.group(3)}"

        # Fix 2: Type of Policy — append "Policy" if not explicitly present
        top = fields.get("type_of_policy", "")
        if top and not re.search(r"policy\s*$", top.strip(), re.I):
            fields["type_of_policy"] = top.strip() + " Policy"

        # Fix 3: Insured Claim No — default to "Awaited" if empty
        if _is_blankish(fields.get("insured_claim_no")):
            fields["insured_claim_no"] = "Awaited"

        # Fix 4: Is Different Than Intended — re-decide with the fuzzy matcher
        # (an inherited/cached "Yes" from the old substring test is corrected
        # here too) and justify the answer when it really is different.
        is_diff = str(fields.get("is_different_than_intended", "") or "")
        if is_diff.strip().lower().startswith("yes"):
            place_at = fields.get("place_held_at", "")
            risk_loc = (fields.get("solar_risk_location", "")
                        or fields.get("wtg_location", "")
                        or fields.get("erection_project_location", "")
                        or fields.get("location_of_loss", ""))
            if place_at and risk_loc:
                from backend.rag.loc_match import location_match as _loc_match
                _same, _score, _why = _loc_match(place_at, risk_loc)
                if _same:
                    fields["is_different_than_intended"] = "No"
                else:
                    fields["is_different_than_intended"] = (
                        f"Yes — the survey was held at {place_at}, whereas the "
                        f"risk location as per the policy is {risk_loc}; "
                        f"{_why}."
                    )
                fields["_loc_match_reason"] = _why

        # Fix 5: Replace "stakeholders" with "underwriters" in all text fields
        for k in list(fields.keys()):
            v = fields.get(k, "")
            if isinstance(v, str) and "stakeholder" in v.lower():
                fields[k] = re.sub(r"\bstakeholders?\b", "underwriters", v, flags=re.I)

        # Fix 6: Replace "the inspection team" with "we" in all text fields
        for k in list(fields.keys()):
            v = fields.get(k, "")
            if isinstance(v, str) and "inspection team" in v.lower():
                fields[k] = re.sub(r"\bthe\s+inspection\s+team\b", "we", v, flags=re.I)
                fields[k] = re.sub(r"\bThe\s+inspection\s+team\b", "We", fields[k])

        # Fix 7: Clean double arrows ➤➤ in ALL fields
        for k in list(fields.keys()):
            v = fields.get(k, "")
            if isinstance(v, str) and "➤" in v:
                fields[k] = re.sub(r'➤\s*➤', '➤', v)

        # Fill empty fields: previously set to "N/A" but now we leave them EMPTY
        # so the PDF renderer can SKIP them entirely instead of showing "N/A"
        # Only set N/A for fields that MUST appear even when empty (very few)
        _MUST_SHOW_NA = {
            "is_different_than_intended",  # comparison field, always needs a value
            "reason_of_delay",  # always show — "No" if not delayed
        }

        # Apply field memory BEFORE any fallback, so remembered values fill
        # fields that would otherwise be empty. Memory is per-insured, never
        # overrides freshly-extracted values.
        try:
            from backend.rag.field_memory import apply_memory
            fields = apply_memory(fields)
        except Exception as e:
            log.debug("field_memory skipped: %s", e)

        for nf in _MUST_SHOW_NA:
            if nf not in fields or not fields[nf].strip():
                fields[nf] = "N/A"

        # Clean up: remove fields that are just "N/A", "NA", "None", etc. 
        # so they don't appear in the report at all
        # BUT keep "Awaited" for reserve/liability fields (it's meaningful there)
        _na_variants = {"n/a", "na", "none", "null", "-", "n.a.", "n.a"}
        _keep_awaited_keys = {"preliminary_reserve", "basis_of_reserve", "liability_under_policy",
                              "insurer_claim_no", "sum_insured_table"}
        for k in list(fields.keys()):
            v = (fields.get(k, "") or "").strip().lower()
            if v in _na_variants and k not in _MUST_SHOW_NA:
                del fields[k]
            # Don't remove "awaited" from keys where it's meaningful
            elif v == "awaited" and k not in _keep_awaited_keys:
                del fields[k]

        # ── BUILD DOCUMENT REPOSITORY from already-loaded all_pages ─────────
        # NO disk re-read — classify pages we already have in memory
        def _build_doc_repo_from_pages(pages):
            repo = {k: {"pages": [], "full_text": ""} 
                    for k in ("POLICY","JIR","INTIMATION","REPAIR_EST","POLICE","STATEMENT","OTHER")}
            # Group pages by filename first
            from collections import defaultdict
            by_file = defaultdict(list)
            for fn, pg, tx in pages:
                by_file[fn].append((fn, pg, tx))
            for fn, file_pages in by_file.items():
                fn_l = fn.lower()
                sample = " ".join(t for _,_,t in file_pages[:3])[:2000].lower()
                if any(k in fn_l for k in ("policy","schedule","proposal")): dtype = "POLICY"
                elif any(k in fn_l for k in ("jir","joint","inspection","mom","minutes","survey_report")): dtype = "JIR"
                elif any(k in fn_l for k in ("intim","mail","email","appoint")): dtype = "INTIMATION"
                elif any(k in fn_l for k in ("repair","estimate","quote","restoration")): dtype = "REPAIR_EST"
                elif any(k in fn_l for k in ("police","fir","complaint","ncr")): dtype = "POLICE"
                elif any(k in fn_l for k in ("statement","eyewitness","witness","affidavit")): dtype = "STATEMENT"
                elif re.search(r"policy\s*(?:no|schedule)|period\s*of\s*insurance|sum\s*insured.*rs", sample): dtype = "POLICY"
                elif re.search(r"joint\s*inspection|date\s*of\s*survey|held\s*in\s*presence", sample): dtype = "JIR"
                elif re.search(r"from\s*:.*@|subject\s*:|claim\s*intimation", sample): dtype = "INTIMATION"
                elif re.search(r"repair\s*estimate|restoration\s*cost|grand\s*total", sample): dtype = "REPAIR_EST"
                elif re.search(r"first\s*information|police\s*station|fir\s*no", sample): dtype = "POLICE"
                else: dtype = "OTHER"
                repo[dtype]["pages"].extend(file_pages)
            for dtype in repo:
                if repo[dtype]["pages"]:
                    repo[dtype]["full_text"] = "\n\n".join(t for _,_,t in repo[dtype]["pages"])
            return repo

        # ── Document classification: by content, not filename ────────────────
        # Group all pages by filename, then classify each document by what it
        # actually contains. Filename hints are accepted but never required.
        from collections import defaultdict as _dd
        _by_file = _dd(list)
        for fn, pg, tx in all_pages:
            _by_file[fn].append((fn, pg, tx))

        _classified = {"POLICY": [], "JIR": [], "INTIMATION": [], "OTHER": []}
        _doc_lengths = {}     # filename → total char count (tiebreaker)
        _doc_page_counts = {} # filename → total page count (primary sort key)

        for fn, file_pages in _by_file.items():
            full_doc = "\n".join(t for _, _, t in file_pages)
            _doc_lengths[fn] = len(full_doc)
            _doc_page_counts[fn] = len(file_pages)
            fn_l = fn.lower()
            sample = full_doc[:8000].lower()

            # ── Content-based JIR detection ──
            # A JIR (Joint Inspection Report) typically contains MULTIPLE of:
            # "joint inspection", "date of survey", "held in presence", "cause of loss",
            # "place held at", "is it different than intended", "security arrangements"
            jir_signals = sum([
                "joint inspection" in sample,
                "date of survey" in sample,
                "held in presence" in sample or "held in the presence" in sample,
                "cause of loss" in sample,
                "place held at" in sample,
                "different than intended" in sample,
                "security arrangements" in sample,
                "minutes of meeting" in sample,
                not _fire and ("mom" in fn_l or "jir" in fn_l or "joint" in fn_l),   # Fire: never a name
            ])

            # ── Content-based Intimation detection ──
            intim_signals = sum([
                "intimation" in sample,
                "we hereby intimate" in sample,
                "loss intimation" in sample,
                "to the underwriter" in sample and "loss" in sample,
                not _fire and ("intim" in fn_l or "mail" in fn_l or "email" in fn_l),
            ])

            # ── Content-based Policy detection ──
            policy_signals = sum([
                "policy no" in sample or "policy number" in sample,
                "sum insured" in sample,
                "period of insurance" in sample or "policy period" in sample,
                "excess" in sample and ("deductible" in sample or "claim amount" in sample),
                "co-insurance" in sample,
                "endorsement" in sample,
                bool(re.search(r"\b(material damage|machinery breakdown|business interruption|erection all risk|industrial all risk|fire and special perils)\b", sample, re.I)),
            ])

            # Classify by strongest signal — JIR > Intimation > Policy > Other
            if jir_signals >= 3:
                _classified["JIR"].append(fn)
            elif intim_signals >= 2:
                _classified["INTIMATION"].append(fn)
            elif policy_signals >= 2:
                _classified["POLICY"].append(fn)
            elif _fire:
                # Fire ILA: a file NAME never makes a document a policy / survey / mail
                _classified["OTHER"].append(fn)
            else:
                # Fall back to filename hints
                if any(k in fn_l for k in ("jir", "joint", "mom", "minute")):
                    _classified["JIR"].append(fn)
                elif any(k in fn_l for k in ("intim", "mail", "email")):
                    _classified["INTIMATION"].append(fn)
                elif any(k in fn_l for k in ("policy", "schedule", "ear", "iar", "endorsement")):
                    _classified["POLICY"].append(fn)
                else:
                    _classified["OTHER"].append(fn)

        log.info("Doc classification: POLICY=%s JIR=%s INTIMATION=%s OTHER=%s",
                 _classified["POLICY"], _classified["JIR"],
                 _classified["INTIMATION"], _classified["OTHER"])

        # ── Build policy_text_repo with LONGEST POLICY DOC FIRST ──
        # When MULTIPLE policy docs exist, the master policy copy has the most
        # pages (full schedule, all sections, perils, excess clauses).
        # Endorsements / extensions / RHL letters are typically 1-3 pages.
        # 
        # Primary sort: page count (descending) — the longest policy copy wins.
        # Tiebreaker: char count (descending) — denser content wins.
        # 
        # Restriction: only POLICY-classified files participate. We do NOT
        # include OTHER here — unclassified documents could be anything
        # (estimates, photos with text overlay, letters, etc.) and including
        # them dilutes the policy text window with non-policy content.
        # OTHER falls back ONLY if no POLICY docs found at all.
        _policy_files_only = list(_classified["POLICY"])
        if _policy_files_only:
            _policy_files = sorted(
                _policy_files_only,
                key=lambda fn: (_doc_page_counts.get(fn, 0), _doc_lengths.get(fn, 0)),
                reverse=True,
            )
        else:
            # No POLICY-classified docs — fall back to OTHER (last resort)
            _policy_files = sorted(
                list(_classified["OTHER"]),
                key=lambda fn: (_doc_page_counts.get(fn, 0), _doc_lengths.get(fn, 0)),
                reverse=True,
            )

        if _policy_files:
            log.info("Policy docs (longest first by pages): %s",
                     [(fn, _doc_page_counts.get(fn, 0), _doc_lengths.get(fn, 0))
                      for fn in _policy_files])
            policy_text_repo_raw = "\n\n".join(
                "\n".join(t for _, _, t in _by_file[fn])
                for fn in _policy_files
            )
        else:
            policy_text_repo_raw = full_text  # absolute fallback

        # Two representations of the same policy text:
        #   _raw  — keeps the OCR's markdown/HTML tables, so row/column
        #           relationships survive for anything table-aware.
        #   flat  — tags stripped, one "label: value" per cell, which is the
        #           only shape the legacy label regexes were ever written for.
        # Cloud OCR (Sarvam) returns real <table> markup for policy schedules,
        # so without the flattening step every policy regex below matched
        # nothing on scanned policies (same root cause as the JIR fix).
        policy_text_repo = _flatten_markup(policy_text_repo_raw)

        # JIR text repo — by content
        _jir_files = _classified["JIR"]
        if _jir_files:
            jir_text_repo = "\n\n".join(
                "\n".join(t for _, _, t in _by_file[fn])
                for fn in _jir_files
            )
        else:
            jir_text_repo = ""

        # ── KEY FIELDS: regex-based inline (no extra function call needed) ────
        # _ai_extract_key_fields duplicates _post_process_fields — skip it
        _ai_key_result = {}

        # ── LEGACY AI SUM INSURED FALLBACK — ONLY WHEN THE AUTHORITATIVE REPO
        #    DID NOT PRODUCE A COMPLETE SI DATASET ──────────────────────────────
        #
        # The P-pass/repo pipeline is now the authoritative SI extractor. The
        # old `_ai_extract_sum_insured()` is a deep-model duplicate of that work
        # and used to run BEFORE build_repo, so a normal policy paid for:
        #   1) deep policy extraction
        #   2) deep policy-structure extraction
        #   3) another deep SI extraction over the same policy text
        #
        # Do NOT pay #3 when the structured repo already covered every genuine
        # policy/endorsement document. If the repo failed, a policy structure is
        # incomplete, or the legacy pipeline is in use, retain the old extractor
        # as a recovery path. This is a cost optimisation, not an evidence cap.
        # Never for Fire: its sum insured is fire_si_rows, from the ONE policy
        # read, and this fallback is a second full read of the policy text.
        _need_legacy_si = not _fire and not _pe_v2 and _is_blankish(fields.get("si_ai_rows"))
        if _need_legacy_si and policy_text_repo and router:
            _repo_si_complete = False
            if _use_repo and repo:
                _repo_si_complete = True
                _repo_docs = repo.get("documents") or {}
                _has_policy_doc = False
                for _dfn, _dd in _repo_docs.items():
                    if not isinstance(_dd, dict):
                        continue
                    _dt = str(_dd.get("doc_type") or "").upper()
                    if _dt not in ("POLICY", "ENDORSEMENT"):
                        continue
                    _has_policy_doc = True
                    _psd = ((_dd.get("fields") or {}).get("policy_structure")
                            if isinstance(_dd.get("fields"), dict) else None)
                    _skip_reason = str(_dd.get("ps_skipped") or "").strip()
                    _incomplete = bool(_dd.get("incomplete_windows"))
                    # A document deliberately skipped because it is not a
                    # schedule does not make the structured SI pass incomplete.
                    if not _psd and not _skip_reason:
                        _repo_si_complete = False
                        break
                    if _incomplete:
                        _repo_si_complete = False
                        break
                _repo_si_complete = _repo_si_complete and _has_policy_doc
            if not _repo_si_complete:
                _si_notes: List[str] = []
                try:
                    _si_result = _ai_extract_sum_insured(
                        policy_text_repo, router, _si_notes)
                    log.info("legacy AI SI fallback: %d rows", len(_si_result))
                    if _si_result:
                        fields["si_ai_rows"] = json.dumps(
                            _si_result, ensure_ascii=False)
                    for _sn in _si_notes:
                        _prev_si = str(fields.get("_coverage_notes") or "").strip()
                        fields["_coverage_notes"] = (
                            (_prev_si + "; " + _sn) if _prev_si else _sn)
                except Exception as e:
                    log.warning("legacy AI SI fallback failed: %s", e)
            else:
                log.info("legacy AI SI extraction skipped: structured policy "
                         "repository is complete and authoritative")
        elif _need_legacy_si:
            log.info("legacy AI SI extraction skipped: no policy text/router")

        # ─── POLICY PARTICULARS FALLBACK (regex, NO AI) ───────────────────────
        # Co-Insurance table + the 5 policy section blocks (Clauses, Warranties,
        # Conditions, Exclusions, Covers).
        #
        # Runs for BOTH ILA and FSR: the two report types share the whole Policy
        # Particulars section, so gating this on FSR left every ILA without a
        # co-insurance table and without policy lists even when the policy
        # printed them. Every write below is guarded by _is_blankish, so the
        # AI-first structured extraction (doc_repo.policy_structure ->
        # repo_fill) always wins and this only fills what AI could not.
        # Extracted strictly from the policy text; left empty if nothing
        # matches. Empty is acceptable, NOT fabricated.
        # POLICY_ENGINE=v2: the engine owns co-insurance and the five lists.
        if policy_text_repo and not _pe_v2:
            try:
                # Co-Insurance: stored as JSON list of {sno, insurer, percent}
                # rendered as a table in the report. Only set if blank.
                if _is_blankish(fields.get("co_insurance_rows")):
                    _coi = _extract_co_insurance_as_text(policy_text_repo)
                    if _coi:
                        fields["co_insurance_rows"] = _coi
                        log.info("Co-Insurance: %d rows extracted (regex)",
                                 len(json.loads(_coi)))

                # Each of these returns a ➤-bulleted string or empty
                _addon_map = [
                    ("policy_clauses",     _extract_clauses),
                    ("policy_warranties",  _extract_warranties),
                    ("policy_conditions",  _extract_conditions),
                    ("policy_exclusions",  _extract_exclusions),
                    ("policy_addon_covers", _extract_covers),
                ]
                # A list the STRUCTURED pass extracted is governed by the
                # relevance verdicts, and a list those verdicts emptied is a
                # decision, not a hole. Re-running the legacy regex over the
                # raw policy text there would put the whole unjudged inventory
                # back into the report — the exact fail-open this pass closed.
                _structured = set(str(fields.get("_policy_lists_extracted")
                                      or "").split(","))
                for fkey, fn in _addon_map:
                    if fkey in _structured:
                        continue
                    _cur = str(fields.get(fkey) or "").strip()
                    # "As per Policy" is repo_fill's placeholder for "the AI
                    # found no list". Treat it as blank here so the regex
                    # fallback still gets its turn instead of being locked out
                    # by the placeholder.
                    if _is_blankish(_cur) or _cur.lower() == "as per policy":
                        val = fn(policy_text_repo)
                        if val:
                            fields[fkey] = val
                            n_b = val.count("➤")
                            log.info("%s: %d bullets extracted (regex)", fkey, n_b)
            except Exception as _eaddon:
                log.warning("FSR addon regex extraction failed: %s", _eaddon)

        # Apply AI key fields (only fill blanks)
        if _ai_key_result:
            _ai_field_map = {
                "insured_name_only": "_ai_insured_name",
                "insured_address":   "_ai_insured_address",
                "loss_location":     "location_of_loss",
                "place_held_at":     "place_held_at",
                "wtg_location":      "wtg_location",
                "affected_item_name":        "affected_item_name",
                "affected_item_description": "item_description",
            }
            for ai_k, fk in _ai_field_map.items():
                av = _ai_key_result.get(ai_k, "")
                if av and _is_blankish(fields.get(fk)):
                    fields[fk] = _clean(av, fk)
            ai_name = _ai_key_result.get("insured_name_only", "")
            ai_addr = _ai_key_result.get("insured_address", "")
            if ai_name and ai_addr:
                if not re.search(r"\d{6}|mohalla|village|dist|state", ai_name, re.I):
                    cur = fields.get("insured", "")
                    if _is_blankish(cur) or "\n" not in cur:
                        fields["insured"] = f"{ai_name}\n{ai_addr}"

        # ── WINDMILL LOCATION: fix OCR line-breaks in location strings ────────
        for loc_key in ("wtg_location", "location_of_loss", "place_held_at"):
            loc_v = fields.get(loc_key, "")
            if loc_v:
                # Join lines broken by OCR mid-word (e.g. "Khasra no 656/P, V\n/P Jooha")
                loc_v = re.sub(r",\s*\n\s*", ", ", loc_v)  # comma+newline → join
                loc_v = re.sub(r"\n\s*/", "/", loc_v)       # newline before slash → join
                loc_v = re.sub(r"\s{2,}", " ", loc_v).strip(" ,")
                # Strip "Location No. AK052," prefix from WTG serial
                loc_v = re.sub(r"^Location\s*(?:No\.?|Number)\s*[A-Z0-9]{2,10}[A-Z0-9\s]*[,\s]+",
                               "", loc_v, flags=re.I).strip(", ")
                if loc_v:
                    fields[loc_key] = loc_v

        # Apply Section 8 filter: remove person names, doc references, "not mentioned in JIR/MOM"
        _apply_section8_filter(fields)

        # ── GLOBAL: strip "As per JIR/MOM/Intimation" from ALL fields ─────────
        # These internal document names should never appear anywhere in the report.
        _STRIP_DOC_REF_KEYS = {
            "date_of_loss", "cause_of_loss_short", "location_of_loss",
            "affected_item_name", "held_in_presence_of", "place_held_at",
            "documents_collected", "documents_requested", "preamble",
            "nature_extent_of_damage", "observation_and_findings",
            "about_the_insured", "insured_claim",
        }
        for _sk in _STRIP_DOC_REF_KEYS:
            if fields.get(_sk):
                fields[_sk] = _strip_doc_references(fields[_sk])

        # ── Insured's Business, last resort: a lookup of the insured's NAME ──
        # The insured's trade is a fact about the insured. It comes from the
        # documents/API first (everything above); only when they are silent is
        # the insured's own name looked up publicly. It is never derived from
        # the report's project type, and what the lookup returns supports the
        # LINE OF BUSINESS only — never a policy, coverage, project, loss or
        # claim fact. The lookup itself is guarded and returns "" on anything
        # it cannot tie to this insured.
        try:
            _biz_keys = ("solar_insured_business", "wtg_insured_business",
                         "erection_insured_business", "insured_business",
                         "insureds_business")
            _biz_present = [k for k in _biz_keys if k in fields]
            if _biz_present and all(_is_blankish(fields.get(k))
                                    for k in _biz_present):
                from backend.rag.business_lookup import lookup_insured_business
                _biz = lookup_insured_business(fields.get("insured", "") or "")
                if _biz:
                    for _bk in _biz_present:
                        fields[_bk] = _biz
                        prov[_bk] = {"source": "insured_name_lookup"}
        except Exception as _e:
            log.debug("insured business lookup skipped: %s", _e)

        # API precedence (last word): no document-derived cleanup above may
        # overwrite a value the website API supplied.
        if _fire:      # either Fire report: one Fire prefetch slot
            _canonical_parties(fields, prov, _api_fields, repo)
            _restore_api_authoritative(fields, prov, _api_fields, fire_ila=True)
        else:
            _restore_api_authoritative(fields, prov, _api_fields)
            _canonical_parties(fields, prov, _api_fields, repo)
        # a cause phrase filled from an older run (the field cache) is no item name
        from backend.rag.report_text import is_cause_phrase as _is_cause
        if _is_cause(fields.get("affected_item_name"), fields.get("cause_of_loss_short", "")) and str(
                (prov.get("affected_item_name") or {}).get("source") or "") not in (
                    "website_api", "api", "manual"):
            fields.pop("affected_item_name", None)
            prov.pop("affected_item_name", None)
        # Insured / insurer ADDRESS by contractual relationship: the office tied to
        # THIS policy, never a related policy's, never a risk location as the
        # insured's address; disagreements named, never guessed (party_resolver).
        if repo:
            try:
                from backend.rag import party_resolver as _PR
                _dt: Dict[str, str] = {}
                for _fn, _pn, _tx in all_pages or []:
                    _dt[_fn] = _dt.get(_fn, "") + "\n" + str(_tx or "")
                _PR.apply(fields, prov, repo, _api_fields, _dt, fire=_fire)
            except Exception as _e:
                log.warning("party resolution skipped: %s", _e)
        # Which policy the report speaks for, its period (the schedule's own,
        # a differing API value reported) and its validity on the date of
        # loss. After the API re-assertion, so the conflict is decided once,
        # here, and never silently undone.
        if repo:
            try:
                from backend.rag.repo_fill import apply_policy_identity
                # Fire ILA: the case record's period stays displayed (API display precedence)
                apply_policy_identity(repo, fields, prov, api_display=_fire)
            except Exception as _e:
                log.warning("policy identity skipped: %s", _e)
        # POLICY_ENGINE=v2 (last word on the policy keys, the twin of the API
        # re-assertion above): no later writer may change the projection. A
        # key restored here is a writer the gates above missed.
        if _pe_v2:
            from backend.policy_engine.adapter import reassert as _pe_reassert
            _pe_fixed = _pe_reassert(_pe_holder, fields, prov)
            if _pe_fixed:
                log.warning("policy engine v2: later writers touched %s — "
                            "restored to the projection", _pe_fixed)

        # POLICY PARTICULARS (deterministic, zero AI, either engine): what each
        # policy supplied with the case prints about itself -- its own total Sum
        # Insured, its schedule items, the claim it was registered under -- and
        # every related policy kept apart from the primary. Never a selection:
        # which part of a policy responds to the loss stays with the engine.
        _pp_notes: List[str] = []
        if repo:
            try:
                from backend.rag import policy_particulars as _ppm
                from backend.rag.ingestion import session_upload_dir as _sud
                _pp = _ppm.build_policy_particulars(
                    repo, all_pages, str(fields.get("policy_no") or ""), _sud(session_id))
                if _pp.get("primary"):
                    fields[_ppm.PARTICULARS_KEY] = _ppm.dumps(_pp)
                    prov[_ppm.PARTICULARS_KEY] = {"source": "repo:policy_particulars"}
                    _pc = str(_pp["primary"].get("claim_no") or "")
                    if _pc and _is_blankish(fields.get("insurer_claim_no")):
                        fields["insurer_claim_no"] = _pc
                        prov["insurer_claim_no"] = {"source": "claim_correspondence"}
                else:
                    fields.pop(_ppm.PARTICULARS_KEY, None)
                _pp_notes = list(_pp.get("notes") or [])
                # Case identity is the API's; the CONTRACT's own printed product
                # is the policy-content source. A disagreement is surfaced, never
                # silently resolved either way.
                _fc = [n.strip() for n in str(fields.get("_fact_conflicts") or "").split(";")
                       if n.strip() and not n.strip().startswith("POLICY_TYPE_CONFLICT")]
                _ptc = _ppm.type_conflict_note(fields, prov, _pp, api_display=_fire)
                if _ptc:
                    _fc.append(_ptc)
                _fc = [n for n in _fc if not n.startswith("FACT_CONFLICT: total sum insured")]
                _tsc = _ppm.total_si_conflict_note(_pp)
                if _tsc:
                    _fc.append(_tsc)
                if _fc:
                    fields["_fact_conflicts"] = "; ".join(_fc)
                    prov["_fact_conflicts"] = {"source": "repo:multi"}
                else:
                    fields.pop("_fact_conflicts", None)
            except Exception as _e:
                log.warning("policy particulars skipped: %s", _e)

        # Material-fact completeness: every document fact is mapped, reported
        # as unresolved, or not applicable to this department -- or it is named
        # to the surveyor below. Internal telemetry, never printed.
        _audit: Dict[str, Any] = {}
        if repo:
            try:
                from backend.rag.fact_audit import audit_facts
                _audit = audit_facts(repo, fields, prov, department,
                                     [f.key for f in schema])
            except Exception as _e:
                log.warning("material-fact audit skipped: %s", _e)

        # -- Surveyor-visible notes (never printed in the client's report) ----
        # 1. Coverage: pages this run did NOT read. Silent loss is the one
        #    failure mode this system may not have.
        # 2. Engineering-domain checks: reference-guided questions to verify
        #    against the actual wording. They are QUESTIONS, never findings,
        #    and they never write a field value.
        try:
            _cov = list(_COVERAGE_NOTES.get(session_id) or [])
            # Incompleteness markers the extractors already produce were
            # stored and then dropped here, so a field the model never
            # reached looked exactly like a field the document does not
            # carry. Surveyor-visible only; never printed in the report.
            try:
                from backend.llm.router import FAILURE_TEXT as _FT
                for _fn, _d in (repo.get('documents') or {}).items():
                    _iw = _d.get('incomplete_windows') or []
                    if _iw:
                        _why = _FT.get(str(_d.get('incomplete_reason') or ''), '')
                        _cov.append(
                            'EXTRACTION_INCOMPLETE: %s pages %s were not '
                            'fully extracted%s - values printed there may be '
                            'missing from this report'
                            % (_fn, ', '.join(dict.fromkeys(map(str, _iw))),
                               ' (%s)' % _why if _why else ''))
                    # R-2: the relevance re-judge answer was incomplete, so
                    # these rows kept the verdict they already carried.
                    _ri = _d.get('relevance_incomplete') or []
                    if _ri:
                        _cov.append(
                            'POLICY_RELEVANCE_NOT_REJUDGED: %s - %d policy '
                            'row(s) kept their previous relevance flag because '
                            'the re-judge answer was incomplete'
                            % (_fn, len(_ri)))
            except Exception:
                pass
            if _audit:
                from backend.rag.fact_audit import unaccounted_notes, format_limitation_notes
                _cov += unaccounted_notes(_audit)
                # what this report FORMAT has no field for: named apart from missing
                # evidence (a custody claim on a Fire ILA template, say)
                _cov += format_limitation_notes(_audit)
            _cov += _pp_notes
            _obs_missing = (obs or {}).get('_incomplete_units') or []
            if _obs_missing:
                _cov.append(
                    'OBSERVATION_INCOMPLETE: %s could not be written in '
                    'full - no partial text was used'
                    % ', '.join(k.replace('_', ' ') for k in _obs_missing))
            _profile = ""
            try:
                from backend.rag import engineering_domain as _ed
                _ptext = " ".join(t for _, _, t in (all_pages or [])[:12])
                _profile = _ed.detect_profile(
                    _ptext, policy_type=str(fields.get("type_of_policy") or ""),
                    sub_type=sub_type)
                _ps = {}
                try:
                    from backend.rag.repo_fill import _merge_policy_structures
                    _ps = _merge_policy_structures(repo) if _repo_ok else {}
                except Exception:
                    _ps = {}
                _cov += _ed.domain_notes(_profile, fields, _ps)
                fields["_engineering_profile"] = _profile
            except Exception as _e:
                log.debug("domain notes skipped: %s", _e)
            if _cov:
                _prev = str(fields.get("_coverage_notes") or "").strip()
                _all = ([x for x in _prev.split(";") if x.strip()] + _cov)
                fields["_coverage_notes"] = "; ".join(
                    dict.fromkeys(x.strip() for x in _all if x.strip()))
                prov["_coverage_notes"] = {"source": "pipeline"}
                log.info("coverage/domain notes: %d", len(_cov))
        except Exception as e:
            log.debug("coverage notes skipped: %s", e)

        # Final format pass
        for k in list(fields.keys()):
            if k in _AMOUNT_KEYS and fields[k]: fields[k]=_fmt_inr(fields[k])
            elif k in _NAME_KEYS and fields[k]: fields[k]=_fmt_name(fields[k])

        # Section 8: this field set is DERIVED data — stamp the algorithm that
        # produced it, so a later code change cannot keep serving it.
        try:
            from backend.rag.derived_version import stamp as _dv_stamp
            _dv_stamp(fields)
        except Exception as _e:
            log.debug("derived-version stamp skipped: %s", _e)

        from backend.rag.narrative_quality import apply as _writing_quality
        _writing_quality(fields)  # post-evidence internal review, no rewrite/provider

        payload = {
            "status":"ready","updated_at":datetime.utcnow().isoformat(),
            "elapsed_s":round(time.time()-start,2),
            "department":department,"report_type":report_type,"sub_type":sub_type,
            "fields":fields,"field_provenance":prov,
            "detailed_observations":obs,"schema_keys":[f.key for f in schema],
            # internal: the material-fact audit (fact_audit.audit_facts)
            "audit":_audit,
            # the evidence this derived state is built from: a read compares it with the
            # case's active documents (report.get_prefetch_status: evidence_status)
            "evidence_inventory": _evidence_inventory,
            "mode": mode, "report_on_record": _report_on_record,
            "derived_revision": int(_prev_payload.get("derived_revision") or 0) + 1,
            "previous_source_revision": str((_prev_payload.get("fields") or {}).get("source_revision") or ""),
        }
        try:
            # which engine produced THIS field set (secret-free; never printed)
            from backend.rag.derived_version import engine_status as _engine_status
            payload["engine"] = _engine_status()
        except Exception as _e:
            log.debug("engine status skipped: %s", _e)
        SR.checkpoint()
        pipeline.set_report_prefetch(payload, profile=department)
        log.info("Prefetch done %s %.1fs %d fields sub_type=%s", session_id, payload["elapsed_s"], len(fields), sub_type)
        return payload
    except Exception as e:
        log.error("Prefetch failed %s: %s", session_id, e)
        _err = {"updated_at": datetime.utcnow().isoformat(), "error": str(e),
                "elapsed_s": round(time.time()-start, 2)}
        # the previous COMPLETE derived state is kept intact: a failed re-derivation never
        # leaves the case with nothing (the read names the failure)
        payload = (dict(_prev_payload, refresh_error=_err["error"], refresh_failed_at=_err["updated_at"])
                   if _prev_ready else dict(_err, status="error"))
        pipeline.set_report_prefetch(payload, profile=department)
        return payload
