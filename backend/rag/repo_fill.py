"""
repo_fill.py — AKG AI ClaimBrain — Stage 2: exact-field filler
==============================================================
Reads the structured repo (built by doc_repo.build_repo) and fills the report's
EXACT fields. NO AI is used here — these are values that physically exist in the
documents, so they are copied verbatim. This is the half of the report the user
said must NEVER be AI-generated: dates, amounts, item lines, sum insured, policy
excess, clause names, warranties, covers, co-insurance.

Priority chain honoured (same as the architecture rules):
  Website API  >  Field cache  >  THIS repo filler  >  (later) AI narrative

So this filler only fills a field when it is still blank after API + cache. It
never overwrites a value the website API already provided, EXCEPT where the
rules explicitly say the policy document is more authoritative (insured /
insurer name+address) — that override is opt-in per field.

Source tagging: every value written here records which document it came from in
`prov[field] = {"source": "repo:<filename>"}` so the report stays verifiable.

Discrepancy handling: where the same fact appears with different values in
different documents (e.g. broker said Rs 7,00,000 but JIR says Rs 4,15,000),
this filler writes the priority value into the field and records the alternates
in `fields["_amount_discrepancies"]` so the narrative stage can state both and
say "to be reconciled" — exactly as the rules require.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

# Canonical list markers and money format (see backend/rag/report_text.py).
from backend.rag.report_text import BULLET, SUB_BULLET, fmt_money

from backend.rag.doc_repo import repo_get, repo_get_all, has_doc_type

log = logging.getLogger(__name__)


def _blank(v: Any) -> bool:
    s = str(v or "").strip().lower()
    return (not s) or s in {"n/a", "na", "none", "null", "awaited", "-", ""}


def _format_amount(value: Any) -> str:
    """Return an amount as a clean STRING.

    - If the value already contains comma grouping (came verbatim from the
      document, e.g. '84,00,00,000.00'), keep it exactly as-is.
    - If it arrived as a bare number / numeric string (e.g. 8400000000.0,
      which loses the document's formatting), re-group it in the Indian
      system (xx,xx,xx,xxx.dd) so the report still shows a properly formatted
      figure instead of a raw float.
    """
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    # Already formatted with commas → trust the document's exact format.
    if "," in s:
        return s
    # Is it a plain number (optionally with a trailing .0 / .00)?
    m = re.fullmatch(r"(\d+)(?:\.(\d+))?", s)
    if not m:
        return s  # not a plain number; leave untouched
    intpart, dec = m.group(1), m.group(2)
    # Indian grouping: last 3 digits, then groups of 2.
    if len(intpart) > 3:
        head, tail = intpart[:-3], intpart[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        grouped = f"{head},{tail}"
    else:
        grouped = intpart
    # Keep 2 decimals if a decimal part was present (pad/trim to 2).
    if dec is not None:
        dec = (dec + "00")[:2]
        return f"{grouped}.{dec}"
    return grouped


def _as_list(v: Any) -> List[str]:
    """Coerce a repo value (str | list | dict) into a clean list of strings."""
    if v is None:
        return []
    if isinstance(v, list):
        out = []
        for item in v:
            if isinstance(item, dict):
                # e.g. {"insurer": "X", "share": "60%"} or {"item":..,"quantity":..}
                out.append(" — ".join(str(x) for x in item.values() if x))
            elif item is not None and str(item).strip():
                out.append(str(item).strip())
        return out
    if isinstance(v, dict):
        return [f"{k}: {val}" for k, val in v.items() if val]
    s = str(v).strip()
    return [s] if s else []


def _normalize_lengths_to_km(text: str) -> str:
    """metres → km when >=1000 (1500 mtr → 1.5 km); preserves mm and sq.mm.
    Mirrors the helper in report_prefetch so item lines read consistently."""
    if not text:
        return text

    def repl(m: re.Match) -> str:
        num = float(m.group(1).replace(",", ""))
        unit = m.group(2).lower()
        if "mm" in unit or "sq" in unit:
            return m.group(0)
        if num >= 1000:
            km = num / 1000.0
            km_s = f"{km:.2f}".rstrip("0").rstrip(".")
            return f"{km_s} km"
        return m.group(0)

    return re.sub(r"([\d,]+(?:\.\d+)?)\s*(metres|meter|meters|mtr|m)\b",
                  repl, text, flags=re.I)


def _bullet_clause_names(names: List[str]) -> str:
    """Clause NAMES only, one per ➤ bullet (per the rules — names, not text)."""
    out = []
    for n in names:
        n = re.sub(r"\s+", " ", str(n)).strip()
        if not n:
            continue
        # If the model returned clause text, keep just the leading name portion.
        # Heuristic: a name is short; trim anything after the first sentence end.
        if len(n) > 80:
            n = re.split(r"[.:]", n, maxsplit=1)[0].strip()
        out.append(f"{BULLET} {n}")
    return "\n".join(out)


def _join_paragraphs(items: List[str]) -> str:
    """Warranties / conditions / exclusions: full text, one per line."""
    cleaned = [re.sub(r"\s+", " ", str(x)).strip() for x in items if str(x).strip()]
    return "\n".join(cleaned)


# ─────────────────────────────────────────────────────────────────────────────
# Field map: report field key  →  (repo field key, [doc-type priority], kind)
# kind controls formatting:
#   "scalar"   – copy as-is (dates, names, numbers, single lines)
#   "amount"   – numeric; discrepancies tracked
#   "item"     – affected-item line; length-normalised
#   "clauses"  – clause NAMES → ➤ bullets
#   "paras"    – full-text list → newline-joined (warranties/conditions/excl)
#   "list"     – generic list → newline-joined
# ─────────────────────────────────────────────────────────────────────────────
_FIELD_MAP: List[Tuple[str, str, List[str], str]] = [
    # Insured / insurer — policy is authoritative for name+address.
    ("insured",                "insured",            ["POLICY", "JIR", "INTIMATION"], "scalar"),
    ("insurer",                "insurer",            ["POLICY"],                      "scalar"),
    ("policy_no",              "policy_no",          ["POLICY"],                      "scalar"),
    ("policy_period",          "policy_period",      ["POLICY"],                      "scalar"),
    ("type_of_policy",         "type_of_policy",     ["POLICY"],                      "scalar"),
    ("policy_excess",          "policy_excess",      ["POLICY"],                      "bullets"),
    ("sum_insured_table",      "sum_insured",        ["POLICY"],                      "amount"),

    # Appointment / intimation
    ("appointed_by",           "appointed_by",       ["INTIMATION"],                  "scalar"),
    ("date_of_appointment",    "intimation_date",    ["INTIMATION"],                  "scalar"),

    # Loss / item — JIR is primary for quantities, dates, amounts.
    ("date_of_loss",           "date_of_loss",       ["JIR", "POLICE", "INTIMATION"], "scalar"),
    ("location_of_loss",       "location_of_loss",   ["JIR", "POLICY"],               "scalar"),
    ("affected_item_name",     "affected_item_name", ["JIR"],                         "item"),
    ("item_quantity",          "item_quantities",    ["JIR", "INVOICE"],              "qtylist"),
    ("md_intimated_loss",      "estimated_loss",     ["JIR"],                         "amount"),
    # Claim amount semantics: the INITIAL ESTIMATE (md_intimated_loss, above)
    # and the amount the insured later CLAIMS are different business values and
    # must never overwrite one another. A figure only becomes a claim bill when
    # the document itself labels it as claimed (see doc_repo claim_bill_amount);
    # a later document carrying some other amount changes nothing here.
    ("claim_bill_amount",      "claim_bill_amount",  ["INVOICE", "STATEMENT", "GENERAL"], "amount"),

    # Project details — Solar
    ("solar_project_capacity", "project_capacity",   ["JIR", "POLICY"],               "scalar"),
    ("solar_commissioning_date","commissioning_date",["POLICY", "JIR"],               "scalar"),
    ("solar_risk_location",    "risk_location",      ["POLICY"],                      "scalar"),
    ("solar_insured_business", "insured_business",   ["POLICY", "JIR"],               "scalar"),

    # Project details — WTG (Wind). Several keys share the same document value.
    ("wtg_total_capacity",     "wtg_total_capacity", ["JIR", "POLICY"],               "scalar"),
    ("wtg_total_nos",          "wtg_total_nos",      ["JIR", "POLICY"],               "scalar"),
    ("wtg_affected_capacity",  "wtg_affected_capacity",["JIR"],                       "scalar"),
    ("wtg_commissioning_date", "commissioning_date", ["POLICY", "JIR"],               "scalar"),
    ("wtg_location",           "risk_location",      ["POLICY", "JIR"],               "scalar"),
    ("wtg_insured_business",   "insured_business",   ["POLICY", "JIR"],               "scalar"),

    # Project details — Erection (only Principal + Contractor per AKG format).
    ("erection_principal",     "erection_principal", ["POLICY", "JIR"],               "scalar"),
    ("erection_contractor",    "erection_contractor",["POLICY", "JIR"],               "scalar"),
    # P0-1: without this the EAR commissioning rule (_ear_claim_note in
    # api/report.py) could never fire on an Erection case — it reads
    # erection_commissioning_date / commissioning_date and NOTHING wrote either.
    ("erection_commissioning_date","commissioning_date",["POLICY", "JIR"],            "scalar"),
    ("erection_project_name",  "erection_project_name",["POLICY", "JIR"],             "scalar"),
    ("erection_project_location","risk_location",    ["POLICY", "JIR"],               "scalar"),
    ("erection_contract_value","erection_contract_value",["POLICY", "JIR"],           "amount"),

    # Security — JIR only
    ("security_arrangement_name","security_arrangement",["JIR"],                     "scalar"),
    ("security_guards",        "security_guards",    ["JIR"],                         "scalar"),
    ("cctv_detail",            "cctv_detail",        ["JIR"],                         "scalar"),

    # Survey particulars — JIR
    ("date_of_survey",         "date_of_survey",     ["JIR"],                         "scalar"),
    ("held_in_presence_of",    "held_in_presence_of",["JIR"],                         "scalar"),
    ("place_held_at",          "place_held_at",      ["JIR"],                         "scalar"),

    # Policy schedule lists
    ("policy_clauses",         "clause_names",       ["POLICY"],                      "clauses"),
    ("policy_warranties",      "warranties",         ["POLICY"],                      "paras"),
    ("policy_conditions",      "conditions",         ["POLICY"],                      "paras"),
    ("policy_exclusions",      "exclusions",         ["POLICY"],                      "paras"),
    ("policy_addon_covers",    "covers",             ["POLICY"],                      "list"),
    ("co_insurance_rows",      "co_insurance",       ["POLICY"],                      "list"),

    # P1-1: schema keys that had no repo mapping at all — regex-only or blank.
    ("deductible_excess",      "deductible_excess",  ["POLICY"],                      "scalar"),
    ("documents_collected",    "documents_collected",["JIR", "MOM"],                  "bullets"),
    ("documents_requested",    "documents_requested",["JIR", "MOM"],                  "bullets"),
    ("reason_of_delay",        "reason_of_delay",    ["JIR", "INTIMATION"],           "scalar"),
]


# ── Affected items: structured evidence, no AI ───────────────────────────────
# The item name, its specification, its quantity and its unit are EXACT values.
# They are extracted per item (see doc_repo item_quantities) and are written
# into the report's affected-items cell verbatim, so the model is never asked
# to re-state -- and therefore never gets to summarise away -- item detail.
#
# Nothing is invented here: an item with no stated quantity keeps its name and
# specification and simply carries no figure. Grouping is printed only when the
# source document itself printed one.

def _item_rows(value: Any) -> List[Dict[str, str]]:
    """Normalise the extracted item list to {name, spec, qty, unit, category}.

    Accepts the current object shape and the older {item, quantity} pairs, a
    bare list of strings, or a single string -- older repos must keep working.
    """
    rows: List[Dict[str, str]] = []

    def _s(d: Dict[str, Any], *keys: str) -> str:
        for k in keys:
            v = d.get(k)
            if v is None:
                continue
            t = str(v).strip()
            if t and t.lower() not in ("null", "none", "n/a", "na", "-"):
                return t
        return ""

    items = value if isinstance(value, list) else ([value] if value else [])
    for it in items:
        if isinstance(it, dict):
            rows.append({
                "name":     _s(it, "item", "name", "description"),
                "spec":     _s(it, "specification", "spec", "model", "make_model"),
                "qty":      _normalize_lengths_to_km(_s(it, "quantity", "qty")),
                "unit":     _s(it, "unit", "uom"),
                "category": _s(it, "category", "group"),
            })
        elif str(it).strip():
            rows.append({"name": _normalize_lengths_to_km(str(it).strip()),
                         "spec": "", "qty": "", "unit": "", "category": ""})
    return [r for r in rows if r["name"] or r["qty"]]


def _item_line(r: Dict[str, str]) -> str:
    head = r["name"]
    if r["spec"] and r["spec"].lower() not in head.lower():
        head = f"{head} ({r['spec']})" if head else r["spec"]
    qty = " ".join(x for x in (r["qty"], r["unit"]) if x).strip()
    return f"{head} — {qty}" if head and qty else (head or qty)


def _item_lines(value: Any) -> List[str]:
    """Flat one-line-per-item rendering (the Quantity field)."""
    return [ln for ln in (_item_line(r) for r in _item_rows(value)) if ln]


def build_affected_items_spec(value: Any) -> str:
    """The 'Affected Items Name and Specification' cell, from item evidence.

    Bulleted, one line per item, grouped under the document's own headings when
    it printed any. Returns "" when there is no item evidence, so the narrative
    path still applies to a case whose documents carry no item list.
    """
    rows = _item_rows(value)
    if not rows:
        return ""
    out: List[str] = []
    seen_cat = None
    for r in rows:
        line = _item_line(r)
        if not line:
            continue
        cat = r["category"]
        if cat and cat != seen_cat:
            out.append(f"<b>{cat}</b>")
            seen_cat = cat
        elif not cat:
            seen_cat = None
        # Canonical bullet, not an arrow: the renderers normalised ➤ to • at
        # render time while the Report Builder showed the arrow, so the screen
        # and the report disagreed about the same value. One marker, written at
        # the source (backend/rag/report_text.BULLET).
        out.append(f"{BULLET} " + line)
    return chr(10).join(out)


def fill_exact_fields(
    repo: Dict[str, Any],
    fields: Dict[str, str],
    prov: Dict[str, Any],
    override_keys: Optional[set] = None,
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    """Fill EXACT report fields from the repo.

    fields / prov are mutated in place AND returned.

    Override policy (global, not case-specific): the repo is a reliable,
    document-grounded source, so it OVERRIDES values that came from the legacy
    regex/heuristic extractors or that are blank. It does NOT override values
    that came from the website API or from the user's manual edits — those are
    authoritative. This is what fixes stale regex values (e.g. an
    affected_item_name of 'solar Panel') being kept instead of the correct
    repo value.
    """
    if not repo:
        return fields, prov
    if override_keys is None:
        override_keys = {"insured", "insurer"}

    # Sources the repo must NOT overwrite.
    _PROTECTED = {"website_api", "api", "manual"}

    def _source_of(k: str) -> str:
        return str((prov.get(k) or {}).get("source", "")).lower()

    for fkey, rkey, pref, kind in _FIELD_MAP:
        existing = fields.get(fkey)
        src = _source_of(fkey)
        # Write when: blank, OR explicitly an override key, OR the existing
        # value is from a non-protected (legacy/regex) source.
        may_write = (
            _blank(existing)
            or (fkey in override_keys)
            or (src not in _PROTECTED)
        )
        if not may_write:
            continue

        got = repo_get(repo, rkey, prefer_doc_types=pref)
        if not got:
            continue
        value, source = got
        if value is None:
            continue

        if kind == "scalar" or kind == "amount":
            # sum_insured may arrive as a dict of {section: amount}. Map the
            # known sections to their sub-field keys and pick the largest as the
            # headline figure; never write a raw str(dict) into the report.
            if kind == "amount" and isinstance(value, dict):
                _sec_map = {
                    "md_fire": "sum_insured_md_fire", "md fire": "sum_insured_md_fire",
                    "material damage (fire)": "sum_insured_md_fire",
                    "md_mb": "sum_insured_md_mb", "md mb": "sum_insured_md_mb",
                    "bi_fire": "sum_insured_bi_fire", "bi fire": "sum_insured_bi_fire",
                    "bi_mb": "sum_insured_bi_mb", "bi mb": "sum_insured_bi_mb",
                }
                best = ""; best_num = -1.0
                for lbl, amt in value.items():
                    a = _format_amount(amt)
                    if not a:
                        continue
                    sk = _sec_map.get(str(lbl).strip().lower())
                    if sk and _blank(fields.get(sk)):
                        fields[sk] = a; prov[sk] = {"source": f"repo:{source}"}
                    try:
                        num = float(re.sub(r"[^\d.]", "", a) or 0)
                    except ValueError:
                        num = 0
                    if num >= best_num:
                        best_num = num; best = a
                if best and _blank(fields.get(fkey)):
                    fields[fkey] = best; prov[fkey] = {"source": f"repo:{source}"}
                continue
            # Single amount → keep document format or re-group a bare number.
            if kind == "amount":
                v = _format_amount(value)
            else:
                v = re.sub(r"\s+\n", "\n", str(value)).strip()
            if not v:
                continue
            # For override fields, only replace when repo value is clearly richer
            # (e.g. policy has name+address but API had bare name).
            if (fkey in override_keys) and not _blank(existing):
                if len(v) <= len(str(existing)):
                    continue
            fields[fkey] = v
            prov[fkey] = {"source": f"repo:{source}"}

        elif kind == "item":
            v = _normalize_lengths_to_km(str(value).strip())
            if v:
                fields[fkey] = v
                prov[fkey] = {"source": f"repo:{source}"}

        elif kind == "bullets":
            # ALL entries as dot bullets, one per line (e.g. every policy
            # excess clause). Accepts a JSON list or a single string; a single
            # entry still gets its dot so the report shows a proper bullet.
            items = []
            if isinstance(value, (list, tuple)):
                items = [str(x).strip() for x in value if str(x).strip()]
            elif isinstance(value, str) and value.strip():
                _s = value.strip()
                if _s.startswith("[") and _s.endswith("]"):
                    try:
                        import ast as _ast
                        _obj = _ast.literal_eval(_s)
                        if isinstance(_obj, (list, tuple)):
                            items = [str(x).strip() for x in _obj if str(x).strip()]
                    except Exception:
                        pass
                if not items:
                    items = [_s]
            if items:
                fields[fkey] = "\n".join(
                    it if it.startswith(("\u2022", "\u27a4")) else f"\u2022 {it}"
                    for it in items)
                prov[fkey] = {"source": f"repo:{source}"}

        elif kind == "qtylist":
            lines = _item_lines(value)
            if lines:
                fields[fkey] = chr(10).join(lines)
                prov[fkey] = {"source": f"repo:{source}"}

        elif kind == "clauses":
            names = _as_list(value)
            bull = _bullet_clause_names(names)
            if bull:
                fields[fkey] = bull
                prov[fkey] = {"source": f"repo:{source}"}

        elif kind == "paras":
            joined = _join_paragraphs(_as_list(value))
            if joined:
                fields[fkey] = joined
                prov[fkey] = {"source": f"repo:{source}"}

        elif kind == "list":
            joined = "\n".join(_as_list(value))
            if joined:
                fields[fkey] = joined
                prov[fkey] = {"source": f"repo:{source}"}

    # ── Discrepancy capture for the loss amount ──────────────────────────────
    # Collect every amount the documents reported so the narrative can state
    # both the JIR figure and the intimated/broker figure and say "to be
    # reconciled" when they differ.
    amount_sources: List[Dict[str, Any]] = []
    for rkey in ("estimated_loss", "reported_loss_amount", "invoice_amount"):
        for c in repo_get_all(repo, rkey):
            if c.get("value"):
                amount_sources.append({
                    "value": str(c["value"]),
                    "source": c.get("source"),
                    "doc_type": c.get("doc_type"),
                    "field": rkey,
                })
    distinct = {re.sub(r"[^\d]", "", a["value"]) for a in amount_sources if a["value"]}
    if len(distinct) > 1:
        fields["_amount_discrepancies"] = "; ".join(
            f"{a['doc_type']} ({a['source']}): {a['value']}" for a in amount_sources
        )
        prov["_amount_discrepancies"] = {"source": "repo:multi"}
        log.info("Loss-amount discrepancy across documents: %s",
                 fields["_amount_discrepancies"])

    # ── Survey fields: clear if no JIR/MOM present (rules: survey data is
    #    JIR-only). The narrative stage will likewise skip Section 9 obs.
    if not (has_doc_type(repo, "JIR") or has_doc_type(repo, "MOM")):
        for k in ("date_of_survey", "held_in_presence_of", "place_held_at"):
            if (prov.get(k, {}) or {}).get("source", "").startswith("repo:"):
                fields.pop(k, None)
                prov.pop(k, None)

    # ── Police terminology: expose the correct term (FIR vs e-complaint) so the
    #    narrative uses it verbatim instead of defaulting to "FIR".
    police = repo_get(repo, "police_doc_type", prefer_doc_types=["POLICE"])
    if police and police[0]:
        fields["_police_doc_type"] = str(police[0]).strip()
        prov["_police_doc_type"] = {"source": f"repo:{police[1]}"}


    # ── Affected items: structured evidence beats narrative ───────────────
    # Item name / specification / quantity / unit are EXACT values. When the
    # documents carry an item list, the report's affected-items cell is built
    # from it verbatim and the model is never asked for that cell at all
    # (generate_narrative fills only what is still blank).
    _items = repo_get(repo, "item_quantities",
                      prefer_doc_types=["JIR", "INVOICE", "STATEMENT"])
    if _items and _items[0] is not None:
        _spec = build_affected_items_spec(_items[0])
        if _spec and _source_of("affected_items_specification") not in _PROTECTED:
            fields["affected_items_specification"] = _spec
            prov["affected_items_specification"] = {"source": f"repo:{_items[1]}"}

    # ── Structured policy pass (AI-first) ─────────────────────────────────
    # Fills sum-insured rows (hierarchical), co-insurance, excess and the five
    # policy lists from doc_repo's structured extraction, then runs the
    # deterministic validators. Runs BEFORE the "As per Policy" fallback so a
    # structured list counts as present.
    _apply_policy_structure(repo, fields, prov)

    # ── Surveyor-convention fallback ──────────────────────────────────────
    # Package/CPP-style policies often do NOT print itemised clause/warranty/
    # condition/exclusion/cover lists (unlike IAR/EAR). The extractor rightly
    # returns null rather than invent — but the report fields must not stay
    # blank. When a POLICY document exists in the repo and a list is absent,
    # fill the standard wording "As per Policy" (same as surveyor practice).
    if "POLICY" in set((repo.get("doc_types") or {}).values()):
        for _pf in ("policy_clauses", "policy_warranties", "policy_conditions",
                    "policy_exclusions", "policy_addon_covers"):
            if _blank(fields.get(_pf)):
                fields[_pf] = "As per Policy"
                prov[_pf] = {"source": "repo:default_as_per_policy"}

    return fields, prov


# ─────────────────────────────────────────────────────────────────────────────
# Structured policy pass — AI-first policy data → report fields (+ validators)
#
# doc_repo.extract_policy_structure returns the policy schedule with its own
# hierarchy intact. This turns that into the fields the renderers consume:
#
#   sum_insured_rows[] + every monetary limit attached to an add-on / warranty
#   / exclusion / clause          -> fields["si_ai_rows"]   (SI table, v2 rows)
#   co_insurance[]                -> fields["co_insurance_rows"]
#   excess[]                      -> fields["policy_excess"]
#   clauses/warranties/…          -> name-only ➤ bullets (limits stay in the
#                                    SI table; the objects keep both)
#
# Nothing is ever "corrected" here. Values that fail a deterministic check are
# reported in fields["_policy_discrepancies"] for the surveyor to resolve.
# ─────────────────────────────────────────────────────────────────────────────
_PROTECTED_SOURCES = {"website_api", "api", "manual"}

# Report field  ->  (policy_structure key, section label used in the SI table)
_POLICY_LIST_MAP: List[Tuple[str, str, str]] = [
    ("policy_addon_covers", "addon_covers", "ADD-ON COVERS"),
    ("policy_warranties",   "warranties",   "WARRANTIES"),
    ("policy_conditions",   "conditions",   "CONDITIONS"),
    ("policy_exclusions",   "exclusions",   "EXCLUSIONS"),
    ("policy_clauses",      "clauses",      "CLAUSES"),
]


def _is_protected(prov: Dict[str, Any], key: str) -> bool:
    """True when the value came from the website API or a manual user edit —
    those outrank the repo and must never be overwritten here."""
    return str((prov.get(key) or {}).get("source", "")).lower() in _PROTECTED_SOURCES


def _digits(s: Any) -> str:
    return re.sub(r"[^\d]", "", str(s or ""))


def _norm_name(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def _merge_policy_structures(repo: Dict[str, Any]) -> Dict[str, Any]:
    """Merge policy_structure from every POLICY document (a case can carry the
    policy plus endorsements). Rows are concatenated in document order and each
    keeps the file it came from."""
    merged: Dict[str, Any] = {}
    for cand in repo_get_all(repo, "policy_structure"):
        val = cand.get("value")
        if not isinstance(val, dict):
            continue
        src = cand.get("source") or ""
        for key, rows in val.items():
            if key == "coverage_status":
                if isinstance(rows, dict):
                    merged.setdefault(key, {}).update(rows)
                continue
            if key == "premium":
                if isinstance(rows, dict):
                    merged.setdefault(key, {}).update(rows)
                continue
            if not isinstance(rows, list):
                continue
            for r in rows:
                if isinstance(r, dict):
                    row = dict(r)
                    row.setdefault("source_file", src)
                    merged.setdefault(key, []).append(row)
    return merged


def _relevant(row: Dict[str, Any]) -> bool:
    """Does this policy row govern the reported loss? (doc_repo prompt rule 13)

    Absent flag = relevant. An older repo carries no flag at all, and the
    prompt itself says to answer true when the documents do not settle it:
    keeping a row costs a glance, dropping a real one costs the claim.
    """
    v = row.get("applies_to_loss")
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "no", "0")
    return bool(v)


def _si_row(desc: str, amount: str = "", sl_no: str = "", level: int = 1,
            section: str = "", value_kind: str = "main_si",
            source_file: str = "", source_label: str = "",
            applies_to_loss: bool = True, relevance: str = "") -> Dict[str, Any]:
    """One canonical v2 SI row. `amount` may be empty — the renderer prints Nil.
    `description` + `amount` keep the v1 contract the frontend editor reads."""
    return {
        "sl_no": str(sl_no or "").strip(),
        "description": re.sub(r"\s+", " ", str(desc or "")).strip(),
        "amount": str(amount or "").strip(),
        "level": int(level),
        "section": str(section or "").strip(),
        "value_kind": str(value_kind or "main_si"),
        "source_label": str(source_label or "").strip(),
        "source_file": str(source_file or "").strip(),
        # Phase 13: relevance is a FLAG. The row is always kept in the data —
        # the renderer decides what to print, the surveyor can still see all.
        "applies_to_loss": bool(applies_to_loss),
        "relevance": str(relevance or "").strip(),
    }


# 42 -- the Covers / Add-on Covers list carries cover NAMES only. Extraction
# sometimes returns the whole clause wording as the cover "name" (a policy
# prints the two together). A cover name is a noun phrase, not a sentence, so
# the descriptive tail after the first sentence terminator is dropped from the
# PRINTED list. Nothing is lost: the full wording stays in the policy structure
# (doc_repo), in the item object, and in the Policy Particulars review
# dropdown, which is where clause detail belongs.
_COVER_DESC_RE = re.compile(r"(?<=[a-z0-9)])\s*[.;]\s+.*$", re.S)


def _cover_name_only(text: str) -> str:
    """'Debris Removal Cover' from 'Debris Removal Cover. This clause pays...'.
    Returns the input unchanged when it already reads as a bare name."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    head = _COVER_DESC_RE.sub("", t).strip(" .;,")
    return head or t


def _named_item(row: Dict[str, Any]) -> str:
    """'EAR 010 – Warranty Concerning Underground Cables' from {code, name}.
    The endorsement code is a label for the item, not the item itself."""
    name = re.sub(r"\s+", " ", str(row.get("name") or "")).strip()
    code = re.sub(r"\s+", " ", str(row.get("code") or "")).strip()
    if code and name and code.lower() not in name.lower():
        return f"{code} – {name}"
    return name or code


# ── P6: clause / warranty / condition / exclusion / add-on hierarchy ──────────
# A policy PDF wraps one sentence across several printed lines and OCR turns
# every wrap into a line break, so a single clause used to arrive as three
# "items" and print as three bullets. The model now tags each row
# kind=heading|item|continuation (rule 11 in _POLICY_STRUCTURE_QUESTION);
# this joins continuations back onto the item they belong to. The textual
# fallback catches models/older repos that did not send `kind`: a row that
# starts lower-case, or that the previous row's text ran into mid-sentence, is
# a continuation, not a new clause.
_CONT_START_RE = re.compile(r"^[a-z,;)\]]")
_OPEN_END_RE   = re.compile(r"[,;:\-–—]$|\b(?:and|or|of|to|the|for|in|by|with|that|which)$", re.I)


def _merge_continuations(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fold kind='continuation' rows (and OCR line-wraps) into the previous
    item. Headings are kept as their own row so the hierarchy survives."""
    out: List[Dict[str, Any]] = []
    for r in items:
        if not isinstance(r, dict):
            continue
        name = re.sub(r"\s+", " ", str(r.get("name") or "")).strip()
        if not name:
            continue
        kind = str(r.get("kind") or "").strip().lower()
        prev = out[-1] if out else None
        prev_name = str((prev or {}).get("name") or "").strip()
        is_cont = kind == "continuation"
        if not is_cont and kind not in ("heading", "item") and prev is not None:
            # No usable kind tag — fall back to sentence shape.
            if str((prev or {}).get("kind", "")).lower() != "heading" and (
                    _CONT_START_RE.match(name) or _OPEN_END_RE.search(prev_name)):
                is_cont = True
        if is_cont and prev is not None:
            prev["name"] = f"{prev_name} {name}".strip()
            continue
        row = dict(r)
        row["name"] = name
        row["kind"] = kind or "item"
        out.append(row)
    return out


def _dedupe_across_lists(ps: Dict[str, Any]) -> List[str]:
    """P6: the same policy item must appear in ONE Policy Particulars field.
    'Exclusion of Terrorism Damage' belongs in Exclusions, not also in Clauses.
    Priority is most-specific-first; a name kept by a higher-priority list is
    dropped from the lower ones and the move is reported, never hidden."""
    order = ["exclusions", "warranties", "conditions", "addon_covers", "clauses"]
    seen: Dict[str, str] = {}
    notes: List[str] = []
    for key in order:
        kept = []
        for r in ps.get(key) or []:
            nm = _norm_name(_named_item(r))
            if not nm:
                continue
            owner = seen.get(nm)
            if owner and owner != key:
                notes.append(f"DUPLICATE_POLICY_ITEM: '{_named_item(r)}' "
                             f"kept in {owner}, dropped from {key}")
                continue
            seen[nm] = key
            kept.append(r)
        if key in ps:
            ps[key] = kept
    return notes


# ── Sum Insured qualification ────────────────────────────────────────────────
# A Sum Insured row is a MONETARY DECLARED VALUE. Everything that is a limit, a
# deductible, a percentage, a formula, a cover caption or a "covered upto"
# marker belongs to its own category (excess / covers / clauses / …) and must
# never occupy Sum Insured space. The check is deterministic: the amount has to
# read as a real figure of at least 4 digits and carry none of the markers that
# say "this is a limit, not a sum insured".
_ADDON_SI_SECTION = "ADD-ON COVERS"
_SI_MIN_DIGITS = 4
_SI_NON_MONEY_RE = re.compile(
    r"%|\bper\s*cent|\bpercent|covered\s+up\s*to|covered\s+upto|"
    r"\bup\s*to\b|in\s+excess\s+of|claim\s+amount|\bexcess\b|"
    r"\bdeductible\b|\bnil\b|\bnot\s+covered\b|\bn/?a\b|"
    r"\bday(?:s)?\b|\bhour(?:s)?\b|\bmonth(?:s)?\b|\bweek(?:s)?\b|"
    r"\bwhichever\b|\bsubject\s+to\b|\bminimum\b|\bmaximum\b|"
    r"\baoa\b|\baoy\b",
    re.I)


def is_si_amount(amount: Any) -> bool:
    """True only for a genuine monetary sum-insured figure."""
    a = str(amount or "").strip()
    if not a:
        return False
    if _SI_NON_MONEY_RE.search(a):
        return False
    # "3,16,81,15,444.00" -> the integer part must carry >= 4 digits.
    m = re.search(r"\d[\d,\s]*(?:\.\d+)?", a)
    if not m:
        return False
    whole = re.sub(r"[^\d]", "", m.group(0).split(".")[0])
    return len(whole) >= _SI_MIN_DIGITS


# 35.5 — a row the policy printed as a sum-insured line but left without a
# figure is a GENUINE SI row with no value, not a cover caption. It does not
# belong in the printed table (nothing to state) but it must reach the
# surveyor, so it goes to the Sum Insured dropdown as a "Nil" candidate.
_SI_NIL_RE = re.compile(r"^\s*(?:nil|none|n\.?\s*/?\s*a\.?|not\s+covered|0|-|—)\s*$",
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


def _si_candidate(row: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """One Sum Insured dropdown candidate. Keeps the source serial, the
    complete description and the complete value — nothing abbreviated."""
    return {
        "list": "sum_insured",
        "name": row.get("description", ""),
        "sl_no": row.get("sl_no", ""),
        "amount": row.get("amount", ""),
        "level": row.get("level", 1),
        "section": row.get("section", ""),
        "value_kind": row.get("value_kind", "main_si"),
        "wording": row.get("description", ""),
        "match_status": "si_candidate",
        "reason": reason,
        "source_file": row.get("source_file", ""),
    }


def _build_si_rows(ps: Dict[str, Any]) -> Tuple[List[Dict[str, Any]],
                                                List[str],
                                                List[Dict[str, Any]]]:
    """SI table rows = the schedule's own hierarchy, in the schedule's own
    order, carrying only genuine sum-insured lines.

    Returns (rows, discrepancy messages, sum-insured dropdown candidates).
    A row that is really a clause / warranty / condition / exclusion / cover
    limit / excess / percentage / "covered upto" caption is neither: it is not
    a sum insured at all and it already prints beside its own cover, so it is
    dropped here and reported as SI_NON_MONETARY_ROWS (35.2 / 35.3)."""
    rows: List[Dict[str, Any]] = []
    notes: List[str] = []
    si_cands: List[Dict[str, Any]] = []

    # Whether the relevance pass EXPLICITLY judged each row. _si_row() defaults
    # a missing flag to True (the fail-open rule for rows that carry a value),
    # so the distinction has to be kept here or a figure-less caption from an
    # older repo would read as "judged relevant".
    _judged: List[bool] = []
    for r in ps.get("sum_insured_rows") or []:
        desc = str(r.get("description") or "").strip()
        if not desc:
            continue
        _judged.append(r.get("applies_to_loss") is True)
        try:
            # NOT `r.get("level") or 1` — level 0 is the SECTION HEADING depth
            # and 0 is falsy, so every heading the model returned was silently
            # promoted to level 1 and the schedule's top level disappeared.
            _lv = r.get("level")
            level = int(_lv) if _lv is not None and str(_lv).strip() != "" else 1
        except Exception:
            level = 1
        rows.append(_si_row(
            desc, r.get("amount", ""), r.get("sl_no", ""), level,
            r.get("section", ""), r.get("value_kind") or "main_si",
            r.get("source_file", ""), r.get("source_label", ""),
            _relevant(r), r.get("relevance", ""),
        ))

    # P0-D: an add-on cover's LIMIT is a real monetary exposure for this claim,
    # so a RELEVANT add-on whose limit reads as a figure joins the table as a
    # sub_limit under its own section heading. It is still classified first --
    # a "covered upto ... AOA;AOY" marker, a percentage, a time limit or a
    # caption with no figure is rejected by is_si_amount and never appears.
    # The cover's NAME keeps printing in the Add-on Covers section (names only,
    # see _apply_policy_structure), so nothing is stated twice.
    _addon_si: List[Dict[str, Any]] = []
    for c in ps.get("addon_covers") or []:
        if not isinstance(c, dict):
            continue
        nm = _named_item(c)
        lim = str(c.get("limit") or "").strip()
        if not nm or not lim or not is_si_amount(lim):
            continue
        row = _si_row(nm, lim, "", 1, _ADDON_SI_SECTION, "sub_limit",
                      str(c.get("source_file") or ""), "Limit of Indemnity",
                      _relevant(c), str(c.get("relevance") or ""))
        if _relevant(c):
            _addon_si.append(row)
        else:
            si_cands.append(_si_candidate(
                row, "add-on cover limit not judged relevant to this loss"))
    if _addon_si:
        rows.append(_si_row(_ADDON_SI_SECTION, "", "", 0, _ADDON_SI_SECTION,
                            "section", "", "", True, ""))
        rows.extend(_addon_si)
        _judged.extend([True] * (len(_addon_si) + 1))   # only relevant ones get here

    # Keep genuine monetary sum-insured rows, the section headings that still
    # have children, and any row the relevance pass tied to THIS loss. Nothing
    # is lost from the data — every extracted row is still in the policy
    # structure and reachable from the Sum Insured dropdown.
    _kept = []
    for _i, r in enumerate(rows):
        if _si_level(r) <= 0 or is_si_amount(r.get("amount")):
            _kept.append(r)
            continue
        _amt = str(r.get("amount") or "").strip()
        if not (not _amt or _SI_NIL_RE.match(_amt)) or not r.get("description"):
            # A figure that is not a sum insured (percentage, time limit,
            # "covered upto" marker): not an SI row at all — it prints with
            # whatever cover it belongs to.
            continue
        # P0-C: printed as a sum-insured line with no figure against it.
        # RELEVANT to this loss -> it stays in the table and prints as Nil,
        # because "this cover responds and carries no declared value" is a
        # finding the report must state. Irrelevant -> dropdown candidate.
        if _i < len(_judged) and _judged[_i]:
            _kept.append(r)
        else:
            si_cands.append(_si_candidate(
                r, "sum insured row with no monetary value in the policy"))
    # A heading is kept when a real row belongs under it — anywhere before the
    # next heading at the SAME OR SHALLOWER depth, not merely on the next line.
    # Checking only the next row collapsed Section -> subsection -> item.
    def _is_head(r: Dict[str, Any]) -> bool:
        return str(r.get("value_kind") or "") == "section" or _si_level(r) <= 0

    _out: List[Dict[str, Any]] = []
    for i, r in enumerate(_kept):
        # A heading is structure: keep it when a real row still belongs under
        # it. Testing only the NEXT row collapsed Section -> subsection -> item,
        # because a section followed by a subsection looked childless.
        if _is_head(r) and not any(not _is_head(n) for n in _kept[i + 1:]):
            continue
        _out.append(r)
    if len(_out) != len(rows):
        notes.append("SI_NON_MONETARY_ROWS: %d extracted row(s) were not "
                     "monetary sum-insured values and were kept out of the "
                     "Sum Insured table" % (len(rows) - len(_out)))
    rows = _out

    # Validator 4 — identical description+amount twice is a duplicate, not two
    # different exposures. Keep the first, drop the repeat.
    seen: set = set()
    deduped: List[Dict[str, Any]] = []
    for r in rows:
        key = (_norm_name(r["description"]), _digits(r["amount"]), r["level"])
        if r["amount"] and key in seen:
            notes.append(f"DUPLICATE_SI_ROW: '{r['description']}' repeated with "
                         f"the same amount — kept once")
            continue
        seen.add(key)
        deduped.append(r)

    # Validator 3 — a main-SI row whose description matches an add-on / clause
    # name is that cover's sub-limit, not the policy's sum insured. Retag only;
    # the row is never deleted or its amount changed.
    cover_names = set()
    for _field, pkey, _section in _POLICY_LIST_MAP:
        for r in ps.get(pkey) or []:
            n = _norm_name(_named_item(r))
            if n:
                cover_names.add(n)
    for r in deduped:
        if r["value_kind"] == "main_si" and _norm_name(r["description"]) in cover_names:
            r["value_kind"] = "sub_limit"

    # 35.1/35.5 — a genuine monetary SI row the relevance pass did not tie to
    # this loss is NOT deleted: it stays in the data (the renderer skips it)
    # and it is offered in the Sum Insured dropdown so the surveyor can put it
    # back with one click. Section headings are structure, not candidates.
    for r in deduped:
        if _si_level(r) > 0 and not _relevant(r):
            si_cands.append(_si_candidate(
                r, r.get("relevance") or "not judged relevant to this loss"))

    return deduped, notes, si_cands


def _validate_policy(ps: Dict[str, Any], si_rows: List[Dict[str, Any]]) -> List[str]:
    """Deterministic checks. Report, never repair."""
    notes: List[str] = []

    # Validator 1 — co-insurance shares must total 100%.
    shares = []
    for r in ps.get("co_insurance") or []:
        m = re.search(r"(\d+(?:\.\d+)?)", str(r.get("share") or ""))
        if m:
            shares.append(float(m.group(1)))
    if len(shares) >= 2:
        total = round(sum(shares), 2)
        if abs(total - 100.0) > 0.01:
            notes.append(f"CO_INSURANCE_TOTAL: shares total {total:g}%, not 100%")

    # Validator 2 — premium + tax must equal the printed total premium.
    prem = ps.get("premium") or {}
    if isinstance(prem, dict):
        net, tax, tot = (_digits(prem.get("net")), _digits(prem.get("tax")),
                         _digits(prem.get("total")))
        if net and tax and tot:
            try:
                if int(net) + int(tax) != int(tot):
                    notes.append(
                        f"PREMIUM_MATH: net {prem.get('net')} + tax "
                        f"{prem.get('tax')} does not equal total {prem.get('total')}")
            except ValueError:
                pass

    # Validator 5 — an SI figure identical to a premium / tax figure is almost
    # always a mis-read of the premium block.
    prem_digits = {d for d in (_digits(prem.get(k)) for k in ("net", "tax", "total"))
                   if d} if isinstance(prem, dict) else set()
    for r in si_rows:
        d = _digits(r.get("amount"))
        if d and d in prem_digits:
            notes.append(f"SI_EQUALS_PREMIUM: '{r['description']}' = "
                         f"{r['amount']} matches a premium/tax figure")

    # ── P9-3: more deterministic checks. Every one of these FLAGS, none of
    # them repairs. A value is only ever corrected where the source evidence
    # says so; anything else is the surveyor's call.

    # Validator 6 — impossible percentages anywhere in the structure.
    for r in ps.get("co_insurance") or []:
        m = re.search(r"(\d+(?:\.\d+)?)", str(r.get("share") or ""))
        if m:
            v = float(m.group(1))
            if v <= 0 or v > 100:
                notes.append(f"IMPOSSIBLE_SHARE: {r.get('insurer','?')} share "
                             f"'{r.get('share')}' is outside 0-100%")

    # Validator 7 — exactly one leader when roles are stated at all.
    _roles = [str(r.get("role") or "").strip().lower()
              for r in (ps.get("co_insurance") or [])]
    _leads = [r for r in _roles if r.startswith("lead")]
    if _roles and any(_roles) and len(_leads) > 1:
        notes.append(f"CO_INSURANCE_ROLE: {len(_leads)} insurers marked leader")

    # Validator 8 — malformed amounts. A figure with two decimal points or a
    # stray letter is an OCR artefact, not a number the report should print.
    for r in si_rows:
        a = str(r.get("amount") or "").strip()
        if not a:
            continue
        # More than one decimal point is an OCR artefact, whatever else the
        # string contains ("1.00.000" is not a number, and it does not reach
        # the letters branch below).
        if a.count(".") > 1 and not re.search(r"[A-Za-z]", a):
            notes.append(f"MALFORMED_AMOUNT: '{r['description']}' = '{a}'")
        elif re.fullmatch(r"[\d,]*\.?\d*(?:/-)?", a):
            pass
        elif re.search(r"\d", a) and re.search(r"[A-Za-z]{2,}", a) and "%" not in a:
            # Percentage/formula limits are legitimate prose; a bare figure
            # carrying letters is not.
            if not re.search(r"\b(?:up to|subject|claim|amount|whichever|min|max|nil|not)\b",
                             a, re.I):
                notes.append(f"MALFORMED_AMOUNT: '{r['description']}' = '{a}'")

    # Validator 9 — an excess entry that merely repeats an add-on's excess cell
    # was pulled out of the wrong table.
    _addon_exc = {_norm_name(r.get("excess")) for r in (ps.get("addon_covers") or [])
                  if isinstance(r, dict) and str(r.get("excess") or "").strip()}
    for r in ps.get("excess") or []:
        t = _norm_name(r.get("text"))
        if t and t in _addon_exc and len(str(r.get("text") or "")) < 40:
            notes.append(f"EXCESS_FROM_ADDON_TABLE: '{r.get('text')}' also appears "
                         f"as an add-on's excess column value")
    return notes


def _apply_policy_structure(repo: Dict[str, Any], fields: Dict[str, str],
                            prov: Dict[str, Any]) -> None:
    """Write the structured policy data into report fields. Mutates in place."""
    import json as _json
    ps = _merge_policy_structures(repo)
    if not ps:
        return
    src = "repo:policy_structure"

    # P6 (hierarchy): fold OCR line-wraps back into the item they belong to
    # BEFORE anything reads the lists, so the SI table, the name bullets and
    # the dedup pass all see whole clauses instead of sentence fragments.
    for _lk in ("clauses", "warranties", "conditions", "exclusions", "addon_covers"):
        if isinstance(ps.get(_lk), list):
            ps[_lk] = _merge_continuations(ps[_lk])
    # P6 (duplication): one item, one home.
    _dupe_notes = _dedupe_across_lists(ps)

    # P9-2: an endorsement supersedes the schedule it amends, but the value it
    # replaced is never silently dropped — it is reported so the surveyor sees
    # WHAT changed and can confirm the endorsement really applies to this loss.
    _endorse_notes: List[str] = []
    try:
        _by_doc: Dict[str, Any] = {}
        for _c in repo_get_all(repo, "policy_structure"):
            _by_doc[_c.get("source") or ""] = _c
        _dt = repo.get("doc_types", {}) or {}
        _endorsements = [fn for fn, t in _dt.items() if t == "ENDORSEMENT"]
        for _efn in _endorsements:
            for _eff in ((_by_doc.get(_efn, {}).get("value") or {})
                         .get("endorsement_effect") or []):
                _endorse_notes.append(f"ENDORSEMENT_APPLIED: {_efn}: {_eff}")
        # A field both a POLICY and an ENDORSEMENT supply is a supersede.
        for _k in ("policy_period", "sum_insured", "policy_excess", "type_of_policy"):
            _vals = repo_get_all(repo, _k)
            _pol = [c for c in _vals if c.get("doc_type") == "POLICY"]
            _end = [c for c in _vals if c.get("doc_type") == "ENDORSEMENT"]
            if _pol and _end and str(_pol[0].get("value")) != str(_end[0].get("value")):
                _endorse_notes.append(
                    f"ENDORSEMENT_SUPERSEDES: {_k} — endorsement "
                    f"({_end[0].get('source')}) says '{_end[0].get('value')}', "
                    f"schedule ({_pol[0].get('source')}) said '{_pol[0].get('value')}'")
    except Exception as e:
        log.debug("endorsement reconciliation skipped: %s", e)

    # P6 (catalogue): compare every extracted item against the global clause
    # reference. Exact/strong matches take the catalogue's canonical name so
    # two policies wording the same market clause identically. Everything else
    # stays a REVIEW CANDIDATE — kept in the report with the document's own
    # wording, and surfaced to the surveyor via fields["_clause_candidates"].
    # Nothing is ever invented because wording looked similar.
    _cand_rows: List[Dict[str, Any]] = []
    try:
        from backend.rag.clause_catalogue import classify_items
        for _lk in ("clauses", "warranties", "conditions", "exclusions", "addon_covers"):
            _items = ps.get(_lk) or []
            if not _items:
                continue
            _m, _c = classify_items(_items)
            ps[_lk] = _m + _c          # order preserved: nothing is dropped
    except Exception as e:
        log.debug("clause catalogue matching skipped: %s", e)

    # ── Sum Insured rows (v2, hierarchical, empty amounts preserved) ────────
    si_rows, notes, _si_cands = _build_si_rows(ps)
    _cand_rows.extend(_si_cands)
    if si_rows and not _is_protected(prov, "si_ai_rows"):
        fields["si_ai_rows"] = _json.dumps(si_rows, ensure_ascii=False)
        prov["si_ai_rows"] = {"source": src}
        # Row renames are keyed by POSITION (_label_si_ai_row_3). The row at
        # position 3 is a different line now, so an old rename would relabel
        # the wrong row. Drop them with the rows they described.
        # P4: _si_deleted_keys is position-keyed for exactly the same reason and
        # was NOT being cleared — after a re-extraction a "delete row 3" hid a
        # different row, silently dropping a real Sum Insured line.
        for _stale in [k for k in list(fields)
                       if k.startswith("_label_si_ai_row_")]:
            fields.pop(_stale, None)
            prov.pop(_stale, None)
        if "_si_deleted_keys" in fields:
            fields.pop("_si_deleted_keys", None)
            prov.pop("_si_deleted_keys", None)
        log.info("policy_structure: %d SI rows (%d with amounts)",
                 len(si_rows), sum(1 for r in si_rows if r["amount"]))

    # ── Co-insurance table (renderer shape: sno / insurer / percent) ────────
    coi = ps.get("co_insurance") or []
    if coi and not _is_protected(prov, "co_insurance_rows"):
        out = []
        for i, r in enumerate(coi, 1):
            insurer = str(r.get("insurer") or "").strip()
            if not insurer:
                continue
            office = str(r.get("office") or "").strip()
            # P5: leader/follower goes into the insurer cell rather than a 4th
            # column — both renderers already draw exactly 3 columns, and the
            # role is only ever a short suffix. Rows without a role are
            # unchanged, so old saved reports render identically.
            role = str(r.get("role") or "").strip().lower()
            label = f"{insurer} ({office})" if office else insurer
            if role in ("leader", "lead", "follower", "co-insurer"):
                label = f"{label} — {'Leader' if role.startswith('lead') else 'Follower'}"
            out.append({
                "sno": str(r.get("sl_no") or i).strip() or str(i),
                "insurer": label,
                "percent": str(r.get("share") or "").strip(),
                "role": role,
            })
        if out:
            fields["co_insurance_rows"] = _json.dumps(out, ensure_ascii=False)
            prov["co_insurance_rows"] = {"source": src}

    # ── Excess: every claim-type clause, verbatim ───────────────────────────
    # P6: the claim type is a HEADING and the clause is its VALUE, so they are
    # emitted as a bold parent bullet + a "◦" child line. Both renderers
    # already draw exactly that shape for Loss Items Specifications
    # (_bullet_para sub-styles in the PDF, _bullet_hang at 1.0cm in the DOCX),
    # so this reuses it instead of adding a third bullet mechanism.
    # An add-on's own excess ("Limit of Indemnity | Excess: Policy Excess"
    # inside the add-on table) is NOT a policy excess entry — it stays with the
    # add-on and is only flagged when it collides with a real excess clause.
    exc = ps.get("excess") or []
    _addon_excess = {_norm_name(r.get("excess")) for r in (ps.get("addon_covers") or [])
                     if isinstance(r, dict) and str(r.get("excess") or "").strip()}
    if exc and not _is_protected(prov, "policy_excess"):
        # Phase 13: print the excess provisions that govern THIS loss. If the
        # model marked every one irrelevant, that is a mis-read, not an
        # excess-free policy — fall back to all of them.
        _rel_exc = [r for r in exc if _relevant(r)]
        for _r in exc:
            if _rel_exc and not _relevant(_r):
                _t = re.sub(r"\s+", " ", str(_r.get("text") or "")).strip()
                _ct = re.sub(r"\s+", " ", str(_r.get("claim_type") or "")).strip()
                if _t:
                    _cand_rows.append({
                        "list": "excess",
                        "name": (f"{_ct} \u2014 {_t}" if _ct else _t),
                        "code": "", "wording": _t, "suggested_name": "",
                        "match_status": "not_relevant", "match_score": 0.0,
                        "reason": str(_r.get("relevance") or ""),
                        "source_file": str(_r.get("source_file") or ""),
                    })
        exc = _rel_exc or exc
        lines = []
        for r in exc:
            text = re.sub(r"\s+", " ", str(r.get("text") or "")).strip()
            ctype = re.sub(r"\s+", " ", str(r.get("claim_type") or "")).strip()
            if not text:
                continue
            # A bare restatement of an add-on's excess cell (often literally the
            # words "Policy Excess") is a column value, not an excess clause.
            if _norm_name(text) in _addon_excess and len(text) < 40:
                continue
            # Formatting rule: the claim type is a HEADING (bold, no bullet)
            # and the clause is the bullet under it --
            #     Material Damage
            #     ➤ 5% of claim amount subject to a minimum of 1,000,000
            if ctype and _norm_name(ctype) not in _norm_name(text):
                lines.append(f"<b>{ctype}</b>")
                lines.append(f"{BULLET} {text}")
            else:
                lines.append(f"{BULLET} {text}")
        if lines:
            fields["policy_excess"] = "\n".join(lines)
            prov["policy_excess"] = {"source": src}

    # ── The five policy lists: NAMES only. Their monetary limits already went
    #    into the SI table above; the underlying objects keep both.
    _unplaced_limits: List[str] = []
    for fkey, pkey, _section in _POLICY_LIST_MAP:
        items = ps.get(pkey) or []
        if not items or _is_protected(prov, fkey):
            continue
        # Two decisions per item:
        #   * kind="heading" is a sub-heading in the policy, not a clause -- it
        #     prints as a BOLD HEADING with no bullet and the items under it are
        #     the bullets (Policy Particulars formatting rule).
        #   * an item is auto-inserted only when it is RELEVANT to this loss
        #     and -- for clauses specifically -- confirmed by the master
        #     catalogue. Everything else becomes a selectable candidate the
        #     surveyor can insert from the Policy Particulars dropdown. Nothing
        #     is dropped and nothing unconfirmed is assumed.
        lines = []
        for r in items:
            n = _named_item(r)
            if not n:
                continue
            if str(r.get("kind") or "").lower() == "heading":
                lines.append(f"<b>{n}</b>")
                continue
            # P0-D: the ADD-ON COVERS section carries cover NAMES only. A
            # monetary add-on limit is an exposure and goes to the Sum Insured
            # table (see _build_si_rows); a limit that is NOT a sum insured (a
            # time limit, a percentage, a formula) cannot go there, so it is
            # reported to the surveyor rather than silently dropped or glued
            # onto the cover's name. Clause / warranty / condition / exclusion
            # limits keep printing beside their own item -- they have no other
            # home.
            _lim = re.sub(r"\s+", " ", str(r.get("limit") or "")).strip()
            if pkey == "addon_covers":
                text = _cover_name_only(n)
                if _lim and not is_si_amount(_lim):
                    _unplaced_limits.append(f"{n}: {_lim}")
            else:
                text = f"{n} \u2014 Limit: {_lim}" if _lim else n
            _confirmed = (pkey != "clauses"
                          or str(r.get("match_status") or "") in ("exact", "strong"))
            if _relevant(r) and _confirmed:
                lines.append(f"{BULLET} {text}")
            else:
                _cand_rows.append({
                    "list": pkey,
                    "name": text,
                    "code": str(r.get("code") or ""),
                    "wording": text,
                    "suggested_name": str(r.get("suggested_name") or ""),
                    "match_status": str(r.get("match_status") or "unmatched"),
                    "match_score": r.get("match_score", 0.0),
                    "reason": ("not relevant to this loss" if not _relevant(r)
                               else "not confirmed by the master catalogue"),
                    "source_file": str(r.get("source_file") or ""),
                })
        if lines:
            fields[fkey] = "\n".join(lines)
            prov[fkey] = {"source": src}

    # Everything discovered but not auto-inserted reaches the surveyor through
    # the existing Policy Particulars dropdown.
    if _cand_rows:
        fields["_clause_candidates"] = _json.dumps(_cand_rows, ensure_ascii=False)
        prov["_clause_candidates"] = {"source": src}

    # ── Coverage status (Earthquake / STFI / Terrorism …) ───────────────────
    cs = ps.get("coverage_status") or {}
    if isinstance(cs, dict) and cs:
        line = "; ".join(f"{k}: {v}" for k, v in cs.items() if str(v).strip())
        if line:
            fields["_policy_coverage_status"] = line
            prov["_policy_coverage_status"] = {"source": src}

    # A policy window that returned nothing is a hole in the structure and
    # reads exactly like a policy with no clauses on those pages. The surveyor
    # is told; nothing is guessed to fill it.
    try:
        for _c in repo_get_all(repo, "policy_structure"):
            _iw = (_c.get("value") or {}).get("_incomplete_windows")
            if _iw:
                notes.append(
                    "POLICY_PAGES_NOT_STRUCTURED: %s pages %s returned no "
                    "structure - clauses, excess or sum insured printed there "
                    "are NOT in this report"
                    % (_c.get("source") or "policy", ", ".join(map(str, _iw))))
    except Exception:
        pass

    # ── Deterministic validation — flag, never repair ───────────────────────
    if _unplaced_limits:
        notes.append("ADDON_LIMIT_NOT_TABULATED: " + "; ".join(_unplaced_limits)
                     + " — not a monetary sum insured, so it is not in the Sum "
                       "Insured table and the Add-on Covers section lists "
                       "names only")
    notes = notes + _dupe_notes + _endorse_notes + _validate_policy(ps, si_rows)
    if notes:
        prev = str(fields.get("_policy_discrepancies") or "").strip()
        merged = "; ".join([p for p in (prev,) if p] + notes)
        fields["_policy_discrepancies"] = merged
        prov["_policy_discrepancies"] = {"source": src}
        log.warning("policy discrepancies: %s", merged)
