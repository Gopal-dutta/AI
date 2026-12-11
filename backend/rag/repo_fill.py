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
import os
import json
import re
from typing import Any, Dict, List, Optional, Tuple

# Canonical list markers and money format (see backend/rag/report_text.py).
from backend.rag.report_text import (BULLET, SUB_BULLET, canonical_party,
                                     fmt_money, merge_party, split_party)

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
    ("initial_estimate",       "estimated_loss",     ["JIR"],                         "amount"),
    ("md_intimated_loss",      "reported_loss_amount", ["INTIMATION"],                "amount"),
    # Claim amount semantics: the INITIAL ESTIMATE
    # and the amount the insured later CLAIMS are different business values and
    # must never overwrite one another. A figure only becomes a claim bill when
    # the document itself labels it as claimed (see doc_repo claim_bill_amount);
    # a later document carrying some other amount changes nothing here.
    ("claim_bill_amount",      "claim_bill_amount",  ["INVOICE", "STATEMENT", "GENERAL"], "amount"),
    # A repairer's estimate / quotation is its own amount role: never the initial
    # estimate, the intimated loss or the formal claim (and never the reverse).
    ("repair_estimate",        "repair_estimate",    ["INVOICE", "JIR", "GENERAL"],   "amount"),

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
                "context":  _s(it, "context"),
                # the row's own recorded damage / loss wording: the table's
                # Observed Condition column, never dropped on the way
                "condition": _s(it, "condition", "damage"),
            })
        elif str(it).strip():
            rows.append({"name": _normalize_lengths_to_km(str(it).strip()),
                         "spec": "", "qty": "", "unit": "", "category": "", "context": "",
                         "condition": ""})
    return [r for r in rows if r["name"] or r["qty"]]


# A quantity whose UNIT is a currency is an amount of money, printed as one.
_CURRENCY_UNIT_RE = re.compile(r"^(?:rs\.?|rupees?|inr|₹|/-)$", re.I)


def _item_line(r: Dict[str, str]) -> str:
    head = r["name"]
    if r["spec"] and r["spec"].lower() not in head.lower():
        head = f"{head} ({r['spec']})" if head else r["spec"]
    if r["qty"] and _CURRENCY_UNIT_RE.match(r["unit"] or "") and re.search(r"\d", r["qty"]):
        qty = fmt_money(r["qty"])
    else:
        qty = " ".join(x for x in (r["qty"], r["unit"]) if x).strip()
    line = f"{head} — {qty}" if head and qty else (head or qty)
    # condition first: affected_items._split_body reads a parenthetical that
    # states what happened to the item as the row's Observed Condition
    ctx = "; ".join(x for x in dict.fromkeys(
        str(r.get(k) or "").strip().rstrip(".") for k in ("condition", "context"))
        if x and x.lower() not in line.lower())
    if ctx and line:
        line = f"{line} ({ctx})"
    return line


def _item_lines(value: Any) -> List[str]:
    """Flat one-line-per-item rendering (the Quantity field)."""
    return [ln for ln in (_item_line(r) for r in _item_rows(value)) if ln]


# Set beside `affected_items_specification` when build_affected_items_spec
# wrote it (value: the source document). Never printed.
AFFECTED_ITEMS_STRUCTURED_KEY = "_affected_items_structured"


# A note this module's Fire writer owns. Also matches the tag as an older
# _strip_md mangled it ("FIRELOSSLOCATION"), so a stored note of that form is
# replaced instead of accumulating beside the new one.
_FIRE_OWN_NOTE_RE = re.compile(r"^FIRE_?[A-Z]")


def dedupe_notes(notes: List[str]) -> List[str]:
    """Surveyor notes, each stated once, in order. Two entries naming the same
    source and the same figure ("MOM (a.pdf): Rs. 1,20,000" and "MOM
    (a.pdf): 1,20,000") are one entry; the first wording is kept."""
    seen, out = set(), []
    for n in notes:
        n = str(n or "").strip()
        if not n:
            continue
        head, _, val = n.partition(":")
        digits = re.sub(r"\D", "", val)
        key = (re.sub(r"\s+", " ", head).strip().lower(), digits) if digits else n.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out


_SAFETY_EQUIP_RE = re.compile(
    r"\b(?:fire\s*)?extinguishers?\b|\bhose\s*reels?\b|\bsprinklers?\b|\bhydrants?\b|"
    r"\bfire\s*alarms?\b|\bsmoke\s*detectors?\b", re.I)
# Any word that says the item was harmed, possibly harmed, or is to be tested.
_ANY_HARM_RE = re.compile(
    r"damag|burn|scorch|melt|broke|destroy|charr|affect|deform|crack|soot|smoke|heat|"
    r"water|wet|lost|missing|stolen|theft|fail|defect|inoperat|not\s+working|repair|"
    r"replac|\bmight\b|\bmay\b|possib|potential|suspect|test|inspect", re.I)
# Words that say it WAS harmed (a population line "awaiting repair" is not one).
_HARMED_RE = re.compile(r"damag|burn|scorch|melt|broke|destroy|charr|deform|crack", re.I)
_PRESENT_RE = re.compile(r"\b(?:installed|provided|present|available|fitted|stacked)\b", re.I)
_BULLET_LINE_RE = re.compile(r"^(\s*[•◦➤*]\s*)(.*)$")


def _aff_parts(body: str) -> Tuple[str, str, str, str]:
    """(name, qty, unit, context) of one _item_line rendering."""
    ctx, head = "", body
    m = re.search(r"\(([^()]*)\)\s*$", body)
    # the trailing parenthesis is the CONTEXT after a quantity, or when it is the
    # only one; "Name (spec) (context)" keeps both in the name (harm still read there)
    if m and (" — " in body[:m.start()] or "(" not in body[:m.start()]):
        ctx, head = m.group(1).strip(), body[:m.start()].rstrip()
    q = re.search(r"\s—\s(\d[\d,.]*)\s*([A-Za-z.]*)\s*$", head)
    if q:
        return head[:q.start()].strip(), q.group(1), q.group(2), ctx
    return head.strip(), "", "", ctx


def fire_affected_semantics(text: str, physical: bool = True) -> Tuple[str, List[str]]:
    """(affected items text, lines left out). The AFFECTED ITEMS cell lists what was
    harmed or possibly harmed -- never what was merely there:
      * fire-protection equipment (extinguishers, hose reels, sprinklers, hydrants)
        with no word of harm, and -- in a PHYSICAL-damage loss only -- any item
        recorded only as installed / present / stacked, is left out (reported back,
        never printed as damaged). In a theft the item is the loss itself and its
        context says where it was held ("kept in the storage box"): never dropped;
      * a population and its subsets ('Cartons — 20 Nos. (stacked)', then 4 Nos.
        totally damaged, 6 Nos. partially damaged) stay ONE line: '20 Nos. ..., of
        which 4 Nos. totally damaged and 6 Nos. partially damaged' -- never 30;
      * 'might have been affected / requires inspection' is kept as written.
    A heading left with no item goes too. Deterministic and idempotent."""
    lines = [ln for ln in str(text or "").split("\n")]
    out: List[str] = []
    dropped: List[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = _BULLET_LINE_RE.match(ln)
        if not m:
            out.append(ln)
            i += 1
            continue
        lead, body = m.group(1), m.group(2)
        name, qty, unit, ctx = _aff_parts(body)
        harm = _ANY_HARM_RE.search(ctx or "") or _ANY_HARM_RE.search(name)
        if (_SAFETY_EQUIP_RE.search(name) and not _ANY_HARM_RE.search(ctx or "")) or \
                (physical and ctx and _PRESENT_RE.search(ctx) and not harm):
            dropped.append(body)
            i += 1
            continue
        # a population line followed by its subsets
        if qty and ctx and not _HARMED_RE.search(ctx) and "of which" not in ctx:
            key = re.sub(r"s\b", "", name.lower()).strip()
            subs, j, total = [], i + 1, 0
            while j < len(lines):
                mj = _BULLET_LINE_RE.match(lines[j])
                if not mj:
                    break
                n2, q2, u2, c2 = _aff_parts(mj.group(2))
                if re.sub(r"s\b", "", n2.lower()).strip() != key or not q2 or \
                        not _HARMED_RE.search(c2 or ""):
                    break
                try:
                    total += int(float(q2.replace(",", "")))
                except ValueError:
                    break
                subs.append(f"{q2} {u2} {c2}".replace("  ", " ").strip())
                j += 1
            try:
                pop = int(float(qty.replace(",", "")))
            except ValueError:
                pop = 0
            if subs and total <= pop:
                out.append(f"{lead}{body}, of which " + (", ".join(subs[:-1]) + " and "
                                                        if len(subs) > 1 else "") + subs[-1])
                i = j
                continue
        out.append(ln)
        i += 1
    # a heading (a non-bullet line) with no item under it any more
    final: List[str] = []
    for k, ln in enumerate(out):
        if ln.strip() and not _BULLET_LINE_RE.match(ln):
            nxt = next((x for x in out[k + 1:] if x.strip()), "")
            if not _BULLET_LINE_RE.match(nxt):
                continue
        final.append(ln)
    return "\n".join(final).strip(), dropped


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
        from backend.rag.affected_items import group_heading
        cat = group_heading(r["category"])        # a form's field / section label heads no group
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


_JUDGEMENT_KEYS = frozenset({"applies_to_loss", "relevance", "section_evidence"})


def _without_judgement(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _without_judgement(x) for k, x in v.items() if k not in _JUDGEMENT_KEYS}
    if isinstance(v, list):
        return [_without_judgement(x) for x in v]
    return v


def source_revision(repo: Dict[str, Any], fields: Optional[Dict[str, Any]] = None,
                    prov: Optional[Dict[str, Any]] = None) -> str:
    """The revision of everything a narrative is written FROM: each document's
    content hash, type, roles, incomplete windows and extracted facts, the
    narrative bundle text, and the case record's (API) values. A change to any of
    them stales a saved narrative (regenerated only on an explicit action). Pure
    judgement state is excluded -- relevance verdicts, `ps_ctx`, a role-version
    label -- so a relevance re-judge of the same facts never stales one."""
    import hashlib
    import json as _json
    docs = {n: {"src": str(d.get("src_hash") or ""), "type": d.get("doc_type"),
                "roles": d.get("source_roles"), "incomplete": d.get("incomplete_windows"),
                "facts": _without_judgement(d.get("fields") or {})}
            for n, d in (repo.get("documents") or {}).items() if isinstance(d, dict)}
    record = {k: v for k, v in (fields or {}).items()
              if str(((prov or {}).get(k) or {}).get("source", "")).lower() in ("website_api", "api")}
    return hashlib.sha256(_json.dumps({"documents": docs, "bundle": repo.get("_cache_bundle") or "",
                                       "record": record, "rules": "global3"}, sort_keys=True,
                                      default=str, ensure_ascii=False).encode()).hexdigest()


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
    from backend.rag.fact_semantics import inventory
    import json as _semantic_json
    facts = inventory(repo)
    fields['source_revision'] = source_revision(repo, fields, prov)
    fields["_event_facts"] = _semantic_json.dumps(facts["events"], ensure_ascii=False)
    fields["_amount_facts"] = _semantic_json.dumps(facts["amounts"], ensure_ascii=False)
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

        got = (pick_loss_item_list(repo) if rkey == "item_quantities"
               else repo_get(repo, rkey, prefer_doc_types=pref))
        if not got:
            if rkey == "item_quantities" and src not in _PROTECTED:
                fields.pop(fkey, None)
                prov.pop(fkey, None)
            continue
        value, source = got
        if value is None:
            continue

        if kind == "scalar" or kind == "amount":
            # sum_insured may arrive as a dict of {section: amount}. Map the
            # known sections to their sub-field keys. Preserve every label;
            # magnitude alone never establishes which amount is applicable SI.
            if kind == "amount" and isinstance(value, dict):
                _sec_map = {
                    "md_fire": "sum_insured_md_fire", "md fire": "sum_insured_md_fire",
                    "material damage (fire)": "sum_insured_md_fire",
                    "md_mb": "sum_insured_md_mb", "md mb": "sum_insured_md_mb",
                    "bi_fire": "sum_insured_bi_fire", "bi fire": "sum_insured_bi_fire",
                    "bi_mb": "sum_insured_bi_mb", "bi mb": "sum_insured_bi_mb",
                }
                labelled = []
                for lbl, amt in value.items():
                    a = _format_amount(amt)
                    if not a:
                        continue
                    sk = _sec_map.get(str(lbl).strip().lower())
                    if sk and _blank(fields.get(sk)):
                        fields[sk] = a; prov[sk] = {"source": f"repo:{source}"}
                    labelled.append(f"{lbl}: {a}")
                if labelled and _blank(fields.get(fkey)):
                    fields[fkey] = "\n".join(labelled)
                    prov[fkey] = {"source": f"repo:{source}",
                                  "status": "RECORDED_IN_DOCUMENT",
                                  "applicability": "REQUIRES_CONFIRMATION"}
                continue
            # Single amount → keep document format or re-group a bare number.
            if kind == "amount":
                v = _format_amount(value)
            else:
                v = re.sub(r"\s+\n", "\n", str(value)).strip()
            if fkey in ("insured", "insurer"):
                v = canonical_party(v)      # the name ends at its legal form
            if not v:
                continue
            if (fkey in override_keys) and not _blank(existing):
                if src in _PROTECTED:
                    # The website API's (or the user's) legal NAME stands; a
                    # document may supply only the ADDRESS that value lacks.
                    # Replacing the whole value with a "richer" document block
                    # printed a claim form's "X LTD-Unit-II" as the insured.
                    if split_party(existing)[1] or not split_party(v)[1]:
                        continue
                    fields[fkey] = merge_party(existing, v)
                    prov[fkey] = dict(prov.get(fkey) or {},
                                      address_source=f"repo:{source}")
                    continue
                # Otherwise only replace when the repo value is clearly richer
                # (e.g. the policy has name+address but a regex had a bare name).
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
    # Preserve separate estimates and intimation when both are supplied. The
    # A preliminary estimate never becomes an intimated loss by position.
    estimate = repo_get(repo, "initial_estimate") or repo_get(repo, "estimated_loss")
    if estimate and not _is_protected(prov, "initial_estimate"):
        fields["initial_estimate"] = _format_amount(estimate[0])
        prov["initial_estimate"] = {"source": "repo:" + estimate[1], "amount_type": "INITIAL_ESTIMATE"}
    intimated = repo_get(repo, "intimated_loss") or repo_get(repo, "reported_loss_amount")
    if intimated and not _is_protected(prov, "md_intimated_loss"):
        fields["md_intimated_loss"] = _format_amount(intimated[0])
        prov["md_intimated_loss"] = {"source": "repo:" + intimated[1], "amount_type": "INTIMATED_LOSS"}
    # Item name / specification / quantity / unit are EXACT values. When the
    # documents carry an item list, the report's affected-items cell is built
    # from it verbatim and the model is never asked for that cell at all
    # (generate_narrative fills only what is still blank).
    # The marker says "this value IS the structured specification" to every
    # later reader (report._affected_items_split), so a long, context-rich item
    # line is never re-read as narrative. Written only together with the value.
    fields.pop(AFFECTED_ITEMS_STRUCTURED_KEY, None)
    _items = pick_loss_item_list(repo)
    # Fire ILA: two damaged-item lists that rank equally -- the choice is named, never silent
    _tie = repo.get("_loss_list_tie") if _items else None
    _cov_keep = [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
                 if n.strip() and not n.strip().startswith("AFFECTED_LIST_TIE")]
    if _tie:
        _cov_keep.append("AFFECTED_LIST_TIE: the damaged-item lists of %s rank equally - the table prints the "
                         "list of %s (%s, never a file name) - confirm which list records this loss" % (
                             " and ".join(_tie), _tie[0],
                             "the latest survey visit's own record - the earlier inspection's list stays its "
                             "visit's record" if repo.get("_loss_list_tie_basis") == "latest_visit" else
                             "most damaged-property rows, then the content order"))
    _cov_keep = [n for n in _cov_keep if not n.startswith("ITEM_POSITION_UPDATED")]
    for u in (repo.get("_item_position_updates") or []) if _items else []:
        _cov_keep.append("ITEM_POSITION_UPDATED: %s - %s as recorded at the earlier inspection (%s), %s at the later one (%s) - the table prints the later inspection's position" % (u["item"], u["earlier"], u["earlier_source"], u["current"], u["current_source"]))
    if _cov_keep:
        fields["_coverage_notes"] = "; ".join(_cov_keep)
    else:
        fields.pop("_coverage_notes", None)
    if _items and _items[0] is not None:
        _spec = build_affected_items_spec(_items[0])
        if _spec and _source_of("affected_items_specification") not in _PROTECTED:
            fields["affected_items_specification"] = _spec
            prov["affected_items_specification"] = {"source": f"repo:{_items[1]}"}
            fields[AFFECTED_ITEMS_STRUCTURED_KEY] = str(_items[1] or "structured")
        # PROPERTY AFFECTED is not PROPERTY INSTALLED. A second document (a
        # claim form listing the whole installed array, an invoice for the
        # original supply) carries a DIFFERENT item list, and merging the two
        # would report an installed count as a damaged count. The loss list
        # comes from ONE document, chosen by pick_loss_item_list from what the
        # rows say about themselves; the other lists are reported as
        # unreconciled evidence, never folded in and never silently dropped.
        try:
            _other = [c for c in repo_get_all(repo, "item_quantities")
                      if c.get("source") != _items[1] and c.get("value")]
            _mine = {_norm_name((r or {}).get("item"))
                     for r in (_items[0] or []) if isinstance(r, dict)}
            _diff = []
            for _c in _other:
                for _r in (_c.get("value") or []):
                    if not isinstance(_r, dict):
                        continue
                    _nm = _norm_name(_r.get("item"))
                    _q = str(_r.get("quantity") or "").strip()
                    if _nm and _nm not in _mine and _q:
                        _diff.append("%s: %s %s (%s)"
                                     % (str(_r.get("item")).strip(), _q,
                                        str(_r.get("unit") or "").strip(),
                                        _c.get("source")))
            if _diff:
                _prev = str(fields.get("_amount_discrepancies") or "").strip()
                _note = ("ITEM_LIST_NOT_RECONCILED: the affected-item list was "
                         "taken from %s; these item quantities appear only in "
                         "another document and may describe installed rather "
                         "than affected property - %s"
                         % (_items[1], "; ".join(_diff[:12])))
                fields["_amount_discrepancies"] = (
                    "; ".join([p for p in (_prev,) if p] + [_note]))
                prov["_amount_discrepancies"] = {"source": "repo:multi"}
        except Exception as _e:
            log.debug("item-list reconciliation note skipped: %s", _e)

    # ── A documentary amount read only from a scanned page ─────────────────
    # OCR is an unverified transcription: a figure no other source states (the
    # case record, a digital page, another claim document) is not printed as a
    # definite value. The field says so and the reading goes to the surveyor.
    from backend.rag import evidence_reconcile as _ER
    # Fire ILA: two claim documents stating DIFFERENT formal claim figures -- no document's
    # figure (and never the first file name's) is printed as THE claim; the readings are named
    # (scalar_conflicts: FACT_CONFLICT formal claim amount)
    _claims = claim_figure_readings(repo) if fire_repo(repo) else {}
    if len(_claims) > 1 and not _is_protected(prov, "claim_bill_amount"):
        fields["claim_bill_amount"] = _ER.AMOUNT_REQUIRES_CONFIRMATION
        prov["claim_bill_amount"] = {"source": "repo:multi",
                                     "requires_confirmation": "the claim documents state different formal "
                                                              "claim figures",
                                     "readings": [{"value": v, "documents": s} for v, s in sorted(_claims.items())]}
    _unverified = []
    for _k in ("initial_estimate", "repair_estimate", "claim_bill_amount"):
        _v = fields.get(_k)
        if not _v or _is_protected(prov, _k) or str(_v).strip() == _ER.AMOUNT_REQUIRES_CONFIRMATION:
            continue
        _u = _ER.unverified_amount(repo, fields, prov, _k, _v)
        if _u:
            _unverified.append(_u)
            fields[_k] = _ER.AMOUNT_REQUIRES_CONFIRMATION
            prov[_k] = dict(prov.get(_k) or {}, requires_confirmation=_u["reason"], read_value=_u["value"])
    if _unverified:
        import json as _ujson
        fields[_ER.UNVERIFIED_AMOUNTS_KEY] = _ujson.dumps(_unverified, ensure_ascii=False)
        prov[_ER.UNVERIFIED_AMOUNTS_KEY] = {"source": "repo:multi"}
    else:
        fields.pop(_ER.UNVERIFIED_AMOUNTS_KEY, None)
        prov.pop(_ER.UNVERIFIED_AMOUNTS_KEY, None)

    # ── Fire ILA profile: the one policy read + the claim documents' exact
    #    Fire values (stock, claimed contents, time of loss). No AI.
    # ── Cross-document reconciliation, every profile (surveyor notes only) ──
    # An OCR misread that the same document's digital text disproves is
    # replaced in the item values taken from that document.
    _sc = reconcile_facts(repo, fields, prov)
    apply_verified_readings(fields, prov, _sc["superseded"])
    # An identifier the claim documents read differently: the corroborated reading
    # replaces one that fails its format check; a disputed one is not printed.
    _ids = _json_or(fields.get(_ER.IDENTIFIER_KEY)) or []
    for _k in ("affected_items_specification", "affected_item_name", "item_quantity"):
        _v = str(fields.get(_k) or "")
        if _v and _ids and not _is_protected(prov, _k):
            _new, _chg = _ER.apply_identifiers(_v, _ids)
            if _chg:
                fields[_k] = _new
                prov[_k] = dict(prov.get(_k) or {}, identifiers_reconciled=_chg)
    # A rating the documents still dispute is never printed as the item's
    # settled specification, in ANY department: it is reported
    # (_fact_conflicts) and stripped from the affected-item values. A value the
    # surveyor typed (manual) or the API gave is theirs and is left alone.
    for _k in ("affected_items_specification", "affected_item_name"):
        _v = str(fields.get(_k) or "")
        if _v and _sc["conflicts"] and not _is_protected(prov, _k):
            _new = strip_contested(_v, _sc["conflicts"])
            if _new != _v:
                fields[_k] = _new
                prov[_k] = dict(prov.get(_k) or {}, contested_rating_removed=True)

    _fire = repo.get("_profile") == "fire"
    if _fire:
        from backend.rag.fire_coverage import SCHEDULE_KEY, schedule
        import json as _coverage_json
        fields[SCHEDULE_KEY] = _coverage_json.dumps(schedule(repo), ensure_ascii=False)
        prov[SCHEDULE_KEY] = {"source": "repo:multi"}
        fill_fire_fields(repo, fields, prov)

    # ── Structured policy pass (AI-first) ─────────────────────────────────
    # Fills sum-insured rows (hierarchical), co-insurance, excess and the five
    # policy lists from doc_repo's structured extraction, then runs the
    # deterministic validators. Runs BEFORE the "As per Policy" fallback so a
    # structured list counts as present.
    # Marine cargo shipment particulars; every recorded item row that is not
    # affected property keeps its own relationship (material_projection).
    _dept = report_department(repo)
    if _dept == "Marine":
        fill_marine_fields(repo, fields, prov)
    from backend.rag.material_projection import project as _project_material
    _project_material(repo, fields, prov, marine=_dept == "Marine")
    from backend.rag.fact_audit import record_gate
    record_gate(repo, fields, _dept, "POST_EXTRACTION")       # telemetry: never raises
    # Whose property the affected property is, as the claim documents record it: a
    # loss-brief line for the relevance stage and the input of the interest gate.
    _interest = _ER.interest_line(_ER.property_interest(repo, fields))
    if _interest:
        fields[_ER.INTEREST_KEY] = _interest
        prov[_ER.INTEREST_KEY] = {"source": "repo:multi"}
    else:
        fields.pop(_ER.INTEREST_KEY, None)
        prov.pop(_ER.INTEREST_KEY, None)
    _apply_policy_structure(repo, fields, prov)

    # ── Surveyor-convention fallback ──────────────────────────────────────
    # (Engineering only: a Fire policy is never asked for these lists.)
    # POLICY_ENGINE=v2: the engine's projection is the ONE writer of the policy
    # lists — a list it left empty is a decision, never refilled here.
    from backend.policy_engine import engine_version as _pe_version
    if _fire or _pe_version() == "v2":
        return fields, prov
    # Package/CPP-style policies often do NOT print itemised clause/warranty/
    # condition/exclusion/cover lists (unlike IAR/EAR). The extractor rightly
    # returns null rather than invent — but the report fields must not stay
    # blank. When a POLICY document exists in the repo and a list is absent,
    # fill the standard wording "As per Policy" (same as surveyor practice).
    if "POLICY" in set((repo.get("doc_types") or {}).values()):
        # "As per Policy" is the surveyor's wording for a policy that prints NO
        # itemised list at all. A list the policy DID print and the relevance
        # pass held back is not that: writing the placeholder there would state
        # something about provisions the report deliberately does not carry.
        # NOT popped: the legacy regex fallback in report_prefetch reads it
        # too, so that a list the structured pass produced and the relevance
        # pass emptied is not re-filled from raw policy text with the whole
        # unjudged inventory. Surveyor-only key; it never prints.
        _extracted = set(str(fields.get("_policy_lists_extracted", "")).split(","))
        for _pf in ("policy_clauses", "policy_warranties", "policy_conditions",
                    "policy_exclusions", "policy_addon_covers"):
            if _pf in _extracted:
                continue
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


def _own_notes(fields: Dict[str, Any], prov: Dict[str, Any], key: str, tag: str,
               notes: List[str]) -> None:
    """Replace THIS writer's notes (those starting with `tag`) in the ';'-joined
    surveyor field `key`; everyone else's notes are kept."""
    keep = [p.strip() for p in str(fields.get(key) or "").split(";")
            if p.strip() and not p.strip().startswith(tag)]
    new = keep + [n for n in notes or [] if n]
    if new:
        fields[key] = "; ".join(new)
        prov.setdefault(key, {"source": "repo:multi"})
    else:
        fields.pop(key, None)
        prov.pop(key, None)


def _is_protected(prov: Dict[str, Any], key: str) -> bool:
    """True when the value came from the website API or a manual user edit —
    those outrank the repo and must never be overwritten here."""
    return str((prov.get(key) or {}).get("source", "")).lower() in _PROTECTED_SOURCES


def _digits(s: Any) -> str:
    return re.sub(r"[^\d]", "", str(s or ""))


# Marine cargo SHIPMENT PARTICULARS: report key -> [(repo key, preferred doc types)],
# first found wins. Only what a consignment note / invoice prints; nothing inferred.
_SHIPMENT_MAP: List[Tuple[str, List[Tuple[str, List[str]]]]] = [
    ("consignor", [("consignor", ["GR_LR"]), ("supplier", ["INVOICE"])]),
    ("consignee", [("consignee", ["GR_LR"]), ("buyer", ["INVOICE"])]),
    ("transporter", [("transporter", ["GR_LR"])]),
    ("lr_no", [("lr_no", ["GR_LR"])]),
    ("lr_date", [("lr_date", ["GR_LR"])]),
    ("vehicle_no", [("vehicle_no", ["GR_LR"])]),
    ("invoice_no", [("invoice_no", ["INVOICE"])]),
    ("invoice_date", [("invoice_date", ["INVOICE"])]),
    ("consignment_value", [("invoice_amount", ["INVOICE"])]),
    ("cargo_description", [("cargo_description", ["GR_LR", "INVOICE"])]),
    ("packages", [("packages", ["GR_LR", "INVOICE"])]),
    ("transit_from", [("transit_from", ["GR_LR"])]),
    ("transit_to", [("transit_to", ["GR_LR"])]),
]


def fill_marine_fields(repo: Dict[str, Any], fields: Dict[str, str], prov: Dict[str, Any]) -> None:
    """The Marine cargo report's shipment particulars from the documents that
    print them (consignment note, invoice). A website-API or surveyor value is
    never replaced; a key no document supplies is left blank, never guessed."""
    for fkey, sources in _SHIPMENT_MAP:
        if str((prov.get(fkey) or {}).get("source") or "").lower() in ("website_api", "api", "manual"):
            continue
        for rkey, pref in sources:
            got = repo_get(repo, rkey, prefer_doc_types=pref)
            if got and not _blank(got[0]):
                value, source = got
                fields[fkey] = (_format_amount(value) or str(value)) if fkey == "consignment_value" \
                    else str(value).strip()
                prov[fkey] = {"source": f"repo:{source}"}
                break
        else:
            if str((prov.get(fkey) or {}).get("source") or "").startswith("repo:"):
                fields.pop(fkey, None)
                prov.pop(fkey, None)


def report_department(repo: Dict[str, Any]) -> str:
    """The department whose report this repo's fields are filled for: the one
    the prefetch named (repo['_department']), else the extraction profile's."""
    d = str((repo or {}).get("_department") or "").strip()
    if d:
        return d
    return "Fire" if (repo or {}).get("_profile") == "fire" else "Engineering"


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


# AUTOMATIC INCLUSION FAILS CLOSED, ON EVERY POLICY LIST.
#
# The rule used to be "absent flag = relevant", which is right for EVIDENCE and
# wrong for a REPORT: a policy prints dozens of provisions, almost none of them
# bears on any one loss, and a missing verdict is absent information rather
# than a judgement that the row applies. Fail-open therefore printed the whole
# inventory whenever the relevance pass had not run, had been truncated, or had
# simply not been asked (the case that put communicable-disease and cyber
# exclusions into a stolen-cable ILA).
#
#   verdict TRUE      -> eligible for automatic inclusion
#   verdict FALSE     -> not automatically included
#   NO VERDICT        -> not automatically included
#
# NOTHING IS DELETED. Every row stays in the policy structure, every row that
# is not auto-included becomes a Policy Particulars / Sum Insured candidate the
# surveyor can insert with one click, and the counts (including how many
# carried no verdict at all) are reported in _policy_discrepancies.
#
# Exclusions keep their EXTRA conservatism where it belongs — in the extraction
# and re-judge prompts (doc_repo rule 13a), which forbid answering true for an
# exclusion the evidence does not actually connect to this loss.


# ── Which document's item list describes the LOSS? ───────────────────────────
# PROPERTY AFFECTED is not PROPERTY INSTALLED, and the document type does not
# tell them apart: on a real case the JIR's item list was the whole installed
# array ("Solar Panels/Module damaged ... 424 panels" — the site's module count,
# carried over from the plant description) while the survey observation carried
# the actual loss ("Reported Damaged/Missing Items: DC Cable 3,500 metres").
# Preferring by doc_type alone therefore reported an installed count as a
# damaged count. The list is chosen from what the ROWS say about themselves.
_LOSS_WORDS_RE = re.compile(
    r"damag|missing|stolen|theft|burglar|affected|\bloss\b|burn|broken|"
    r"destroy|removed", re.I)
_STOCK_WORDS_RE = re.compile(
    r"specification\s+of|equipment\s+detail|installed|supplied|supply|"
    r"delivery|bill\s+of|packing\s+list|inventory|as\s+per\s+invoice", re.I)
# Only used to break a tie between two lists that score the same.
_ITEM_DOC_ORDER = ["JIR", "GENERAL", "STATEMENT", "INTIMATION", "INVOICE"]


def _loss_list_score(cand: Dict[str, Any]) -> float:
    rows = [r for r in (cand.get("value") or []) if isinstance(r, dict)]
    if not rows:
        return -99.0
    ctx = " ".join(str(r.get("category") or "") + " " + str(r.get("item") or "")
                   for r in rows)
    score = 0.0
    if _LOSS_WORDS_RE.search(ctx):
        score += 3.0
    if _STOCK_WORDS_RE.search(ctx):
        score -= 3.0
    if str(cand.get("doc_type") or "") == "INVOICE":
        # An invoice states what was bought, never what was lost.
        score -= 2.0
    # A list that states quantities is more likely the surveyed loss than a
    # bare mention; a list of ONE unquantified item is usually the intimation.
    score += min(1.0, sum(1 for r in rows
                          if str(r.get("quantity") or "").strip()) / 2.0)
    try:
        score -= 0.1 * _ITEM_DOC_ORDER.index(str(cand.get("doc_type") or ""))
    except ValueError:
        score -= 0.6
    return score


def pick_loss_item_list(repo: Dict[str, Any], prefer_source: str = "") -> Optional[Tuple[Any, str]]:
    """(rows, source_file) for the item list that describes THIS LOSS, or None.

    Every other document's list stays in the repo as background evidence and is
    reported as unreconciled — it is never merged in (§12: conflicting evidence
    is flagged, not silently reconciled).

    `prefer_source`: the list a stored report was built from (its marker) stays its list
    while it is still eligible -- a saved decision changes only when the report is
    prepared again. Fire ILA: lists that rank equally are taken by their number of
    damaged-property rows, then their content order (never their file names); an equal
    choice is recorded in repo['_loss_list_tie'] for the surveyor note.
    """
    # The policy answers "was it insured?", never "what was damaged?": a
    # schedule's list of insured machines is not a loss list, whatever its
    # rows say (_fire_covered_items matches the two instead). Only a document
    # read AS the schedule is excluded: a claim form the classifier called
    # POLICY fails the schedule gate and is claim evidence (_schedule_docs).
    # A POLICY-typed document with no policy structure (a stock statement or
    # a spreadsheet the classifier called POLICY) was never read as one.
    _docs = repo.get("documents") or {}
    _sched = {fn for fn in _schedule_docs(repo)
              if ((_docs.get(fn) or {}).get("fields") or {}).get("policy_structure")}
    cands = [c for c in repo_get_all(repo, "item_quantities")
             if isinstance(c.get("value"), list) and c.get("value")
             and str(c.get("source") or "") not in _sched]
    from backend.rag.source_roles import property_evidence
    eligible, evidence = [], []
    for cand in cands:
        source = str(cand.get("source") or "")
        document = _docs.get(source) or {}
        rows = []
        for row in cand["value"]:
            if not isinstance(row, dict):
                evidence.append({"source": source, "status": "AFFECTED_ITEM_AMBIGUOUS",
                                 "reason": "unsupported item row structure"})
                continue
            decision = property_evidence(row, document)
            evidence.append(dict(decision, source=source, pages=cand.get("pages", "")))
            if decision["relationship"] == "DAMAGED_PROPERTY":
                rows.append(row)
        if rows:
            eligible.append(dict(cand, value=rows))
    # Retained for diagnosis and review, never folded into affected property.
    repo["_property_evidence"] = evidence
    cands = eligible
    repo.pop("_loss_list_tie", None)
    repo.pop("_loss_list_tie_basis", None)
    repo.pop("_item_position_updates", None)
    if not cands:
        return None
    if prefer_source:
        keep = next((c for c in cands if str(c.get("source") or "") == prefer_source), None)
        if keep is not None:
            return _with_recorded_conditions(keep, cands), prefer_source
    if fire_repo(repo):
        # A fragmented, garbled serial list must not outrank a coherent damage
        # inventory merely because it was extracted into more rows.
        def rank(c):
            source_doc = _docs.get(str(c.get("source") or "")) or {}
            quality = str((source_doc.get("fields") or {}).get("transcription_quality") or "").lower()
            contradictory = sum(str(r.get("verification_status") or "").upper() == "CONFLICTED"
                                for r in c.get("value") or [] if isinstance(r, dict)) >= 2
            return quality == "garbled" and contradictory, -_loss_list_score(c), -len(c.get("value") or [])

        def visit(c):
            # equal lists of OUR survey records of different visits: the LATER inspection is the
            # current damage position (the earlier one stays its visit's own record, never merged)
            d = _docs.get(str(c.get("source") or "")) or {}
            if str(d.get("doc_type") or "").upper() not in ("JIR", "MOM"):
                return (0, 0, 0)
            from backend.rag.survey_visits import dates_of
            f = d.get("fields") or {}
            ds = dates_of(" ".join(str(f.get(k) or "") for k in ("date_of_survey", "meeting_date")))
            return tuple(-x for x in max(ds)) if ds else (0, 0, 0)
        best = min(cands, key=lambda c: (rank(c), visit(c), content_key(repo, str(c.get("source") or ""))))
        tied = [c for c in cands if c is not best and rank(c) == rank(best)
                and _item_keys(c.get("value")) != _item_keys(best.get("value"))]
        if tied:
            repo["_loss_list_tie"] = [str(best.get("source") or "")] + [str(c.get("source") or "") for c in tied]
            if visit(best) != (0, 0, 0) and any(visit(c) != visit(best) for c in tied):
                repo["_loss_list_tie_basis"] = "latest_visit"
        # an item an EARLIER visit's record states differently: the table prints the later
        # inspection's position; the earlier reading stays its visit's record and is named
        if visit(best) != (0, 0, 0):
            mine = {_item_key(r): r for r in best.get("value") or [] if isinstance(r, dict)}
            ups = []
            for c in cands:
                if c is best or visit(c) == (0, 0, 0) or visit(c) <= visit(best):
                    continue
                for r in c.get("value") or []:
                    k = _item_key(r) if isinstance(r, dict) else ""
                    q_old, q_new = str((r or {}).get("quantity") or "").strip(), str((mine.get(k) or {}).get(
                        "quantity") or "").strip()
                    if k in mine and q_old and q_new and q_old != q_new:
                        ups.append({"item": str(r.get("item") or k), "earlier": q_old, "earlier_source":
                                    str(c.get("source") or ""), "current": q_new,
                                    "current_source": str(best.get("source") or "")})
            if ups:
                repo["_item_position_updates"] = ups
    else:
        best = max(cands, key=_loss_list_score)
    return _with_recorded_conditions(best, cands), str(best.get("source") or "")


def _item_keys(rows: Any) -> List[str]:
    return sorted(_item_key(r) for r in rows or [] if isinstance(r, dict))


def _item_key(row: Dict[str, Any]) -> str:
    return re.sub(r"[\W_]+", " ", str(row.get("item") or row.get("name") or "")).strip().lower()


def _with_recorded_conditions(best: Dict[str, Any], cands: List[Dict[str, Any]]) -> List[Any]:
    """The chosen list's rows, each carrying every DISTINCT damage condition another
    document records for the SAME item (same name). Lists are never merged -- no row,
    quantity or specification is taken from another document -- but a recorded
    condition of the very item printed ('bent, dented and damaged') is evidence the
    table must not drop. A condition another one already contains is not repeated."""
    extra: Dict[str, List[str]] = {}
    for cand in cands:
        if cand is best:
            continue
        for row in cand.get("value") or []:
            if not isinstance(row, dict):
                continue
            cond = str(row.get("condition") or row.get("damage") or "").strip().rstrip(".")
            if cond and _item_key(row):
                extra.setdefault(_item_key(row), []).append(cond)
    out = []
    for row in best.get("value") or []:
        conds = extra.get(_item_key(row)) if isinstance(row, dict) else None
        if conds:
            have = [c for c in re.split(r"\s*;\s*", str(row.get("condition") or row.get("damage") or "")
                                        .strip().rstrip(".")) if c]
            for c in conds:
                if not any(c.lower() in h.lower() for h in have):
                    have = [h for h in have if h.lower() not in c.lower()] + [c]
            row = dict(row, condition="; ".join(have))
            row.pop("damage", None)
        out.append(row)
    return out


# ── Document status: requested is never received ────────────────────────────
# A sentence a claim document records that says something was NOT made available.
_UNAVAILABLE_RE = re.compile(
    r"\b(?:not\s+(?:been\s+)?(?:available|provided|produced|furnished|submitted|traceable|"
    r"operational|working|functional|recorded)|unavailable|could\s+not\s+be\s+(?:provided|"
    r"produced|retrieved|traced))\b", re.I)
# Where a document's NAME ends: 'CCTV footage confirming ...' -> 'CCTV footage'.
_DOC_NAME_END_RE = re.compile(r"\s+(?:of|with|for|from|by|to|in|on|regarding|showing|"
                              r"confirming|evidencing|related|pertaining|towards|against)\b.*$",
                              re.I)


# The names claim documents usually carry. An OCR misreading of one ('List of Damage
# then') prints under its own name, never as misread. Not exhaustive: an entry no name
# matches closely prints as recorded. Contrasting names ('safe' / 'damaged') are both
# here so one is never read as the other.
_DOC_NAMES = ("Statement", "Written statement", "List of damaged items", "List of damaged stock",
              "List of safe stock", "List of affected items", "Claim form", "Claim bill", "Estimate",
              "Repair estimate", "Quotation", "Invoice", "Purchase invoices", "Stock statement",
              "Stock register", "Bank statement", "FIR", "Police report", "Fire brigade report",
              "Photographs", "Policy copy", "Minutes of meeting", "Joint inspection report",
              "Survey report", "KYC documents", "GST registration certificate", "Repair bill",
              "Salvage details", "Tally sheet", "Delivery challan", "Lorry receipt", "Damage certificate",
              "Inspection report", "Electricity bill", "Load sheet")


def normalise_doc_name(entry: Any) -> str:
    """A recorded document name, with an OCR misreading of a usual name replaced by that
    name: close spelling (>= 0.84) AND every word of four letters or more but the last
    found in it, so 'List of safe stock' is never 'List of damaged stock'."""
    from difflib import SequenceMatcher
    t = re.sub(r"\s+", " ", str(entry or "")).strip()
    low = t.lower().rstrip(" .")
    best, score = "", 0.0
    for n in _DOC_NAMES:
        r = SequenceMatcher(None, low, n.lower()).ratio()
        if r > score:
            best, score = n, r
    _inflect = lambda x: " ".join(re.sub(r"e$", "", re.sub(r"s$", "", w)) for w in re.findall(r"[a-z]+", x))
    if not best or score < 0.84 or best.lower() == low or _inflect(best.lower()) == _inflect(low):
        return t                     # a correct name (or only its plural / singular) stays as recorded
    words = re.findall(r"[a-z]{4,}", low)[:-1]
    target = re.findall(r"[a-z]+", best.lower())
    if all(any(w == x or (x.startswith(w) and len(x) - len(w) <= 2) or
               SequenceMatcher(None, w, x).ratio() >= 0.84 for x in target) for w in words):
        return best
    return t


def document_status(fields: Dict[str, Any], prov: Optional[Dict[str, Any]] = None
                    ) -> Dict[str, List[Any]]:
    """{received, awaited, not_provided} from what the case records, never inferred.

    received      documents_collected, as recorded
    awaited       documents_requested that no record shows as received
    not_provided  a requested document a claim document's own recorded statement
                  says was not available ('the footage was not available'):
                  [(document, the recorded statement)]
    A request is never a receipt: a requested document counts as received only when
    the collected list names it too."""
    from backend.rag.narrative_guard import _doc_tokens, _json_list, _sentences, _stems
    received = list(dict.fromkeys(normalise_doc_name(x) for x in _json_list((fields or {}).get(
        "documents_collected")) if str(x).strip()))
    requested = list(dict.fromkeys(normalise_doc_name(x) for x in _json_list((fields or {}).get(
        "documents_requested")) if str(x).strip()))
    rec_tok = [_stems(_doc_tokens(x)) for x in received]
    statements = []
    for k, v in (fields or {}).items():
        src = str(((prov or {}).get(k) or {}).get("source") or "")
        if isinstance(v, str) and src.startswith("repo:") and _UNAVAILABLE_RE.search(v):
            statements += [s.strip() for s in _sentences(v) if _UNAVAILABLE_RE.search(s)]
    awaited, missing = [], []
    for doc in requested:
        tok = _stems(_doc_tokens(doc))
        if tok and any(r and (tok <= r or (r <= tok and len(r) >= 2)) for r in rec_tok):
            continue                                   # listed as collected too
        head = _stems(_doc_tokens(_DOC_NAME_END_RE.sub("", doc))) or tok
        said = next((s for s in statements if head and head <= _stems(re.findall(r"[a-z]+", s.lower()))),
                    "")
        if said:
            missing.append((doc, said))
        else:
            awaited.append(doc)
    return {"received": received, "awaited": awaited, "not_provided": missing}


def _relevant(row: Dict[str, Any], list_key: str = "") -> bool:
    """May this policy row be included in the report AUTOMATICALLY?

    True only for an EXPLICIT true verdict (doc_repo prompt rule 13). False and
    unjudged both mean "not automatically" — the row is kept as evidence and
    offered as a candidate, never deleted. `list_key` is accepted for call-site
    readability; the rule is now the same for every list.
    """
    v = row.get("applies_to_loss")
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1")
    return v is True


def _judged(row: Dict[str, Any]) -> bool:
    """True when the relevance pass actually returned a verdict for this row."""
    v = row.get("applies_to_loss")
    return not (v is None or (isinstance(v, str) and not v.strip()))


# ── THE applicability engine (COMMON: Fire and Engineering) ──────────────────
# One decision per policy row, three states. The relevance stage answers
# true / false / "uncertain" (doc_repo._REJUDGE_PROMPT); a row it never
# reached is unjudged. Only APPLICABLE reaches the report automatically;
# UNCERTAIN and NOT_APPLICABLE stay candidates with their reason.
APPLICABLE, UNCERTAIN, NOT_APPLICABLE = "applicable", "uncertain", "not_applicable"


def _verdict(row: Dict[str, Any]) -> str:
    """'true' / 'false' / 'uncertain' / '' (never judged)."""
    v = row.get("applies_to_loss")
    if v is True:
        return "true"
    if v is False:
        return "false"
    s = str(v or "").strip().lower()
    if s in ("true", "yes", "1"):
        return "true"
    if s in ("false", "no", "0"):
        return "false"
    return "uncertain" if s else ""


def _why_not(row: Dict[str, Any], v: str) -> str:
    return (str(row.get("relevance") or "").strip()
            or {"false": "not relevant to this loss",
                "uncertain": "the evidence does not establish whether this "
                             "applies to this loss"}.get(
                v, "no relevance verdict was returned for this row"))


def policy_decision(row: Dict[str, Any], applicable: set,
                    active: bool) -> Tuple[str, str]:
    """(decision, reason) for one PROVISION row -- excess, add-on cover,
    clause, warranty, condition, exclusion. Fail-closed (§5.5): only an
    explicit true verdict in a section this claim engages is APPLICABLE."""
    v = _verdict(row)
    if v == "true":
        if _section_ok(row, applicable, active):
            return APPLICABLE, str(row.get("relevance") or "").strip()
        return NOT_APPLICABLE, "this policy section does not apply to this loss"
    return (NOT_APPLICABLE if v == "false" else UNCERTAIN), _why_not(row, v)


def si_context(ps: Dict[str, Any]) -> Dict[str, Any]:
    """What the relevance verdicts establish about the SCHEDULE, once per
    policy: which sections this loss engages (a coverage row tied to it) and
    in which of them an individual Sum Insured row was tied to it. On a
    single-section / sectionless policy the whole policy is one key ('')."""
    secs = {_norm_name(r.get("section")) for lk in _SECTIONED_LISTS
            for r in ps.get(lk) or [] if isinstance(r, dict)} - {""}
    multi = len(secs) >= 2
    engaged, si_true = set(), set()
    for lk in _COVERAGE_LISTS:
        for r in ps.get(lk) or []:
            if isinstance(r, dict) and _verdict(r) == "true":
                k = _norm_name(r.get("section")) if multi else ""
                engaged.add(k)
                if lk == "sum_insured_rows" and _si_level(r) > 0:
                    si_true.add(k)
    app, act = applicable_sections(ps)
    return {"multi": multi, "engaged": engaged, "si_true": si_true,
            "app": app, "act": act}


def si_decision(row: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[str, str]:
    """(decision, reason) for one MONETARY Sum Insured row. The loss is
    understood first (the verdicts), then the section that responds, then
    the value:

      surveyor-selected                                -> APPLICABLE
      its section is not engaged by this loss          -> NOT_APPLICABLE
      explicit true                                    -> APPLICABLE
      explicit false                                   -> NOT_APPLICABLE
      undecided (uncertain / never judged) and another
        row of its section was tied to this loss       -> UNCERTAIN
      undecided, its section engaged, no row tied      -> APPLICABLE (the
        section responds; its declared value is what the claim is measured
        against -- the section-level evidence decides)
      undecided, no section established                -> UNCERTAIN
    """
    if row.get("selected") is True:
        return APPLICABLE, "selected by the surveyor"
    v = _verdict(row)
    why = str(row.get("relevance") or "").strip()
    if not _section_ok(row, ctx["app"], ctx["act"]):
        return NOT_APPLICABLE, why or "policy section not applicable to this loss"
    if v == "true":
        return APPLICABLE, why
    if v == "false":
        return NOT_APPLICABLE, _why_not(row, v)
    k = _norm_name(row.get("section")) if ctx["multi"] else ""
    if k in ctx["si_true"]:
        return UNCERTAIN, _why_not(row, v) + (
            " - another sum insured of this section was tied to the loss")
    if k in ctx["engaged"]:
        return APPLICABLE, why or "applicable policy section - schedule value preserved"
    return UNCERTAIN, (_why_not(row, v) if v else
                       "no policy section could be tied to this loss from the evidence")


# ── Insured interest (COMMON): whose property is the affected property? ──────
# A section that insures the insured's OWN property (material damage, machinery
# breakdown, the insured's equipment / stock / building) responds to property the
# insured owns or holds an interest in. Property the claim documents record as
# ANOTHER party's ('the owner of the container', a customer's goods) falls under a
# liability / care-and-custody section, which responds only when its own trigger
# (the insured's legal or contractual liability) is established. On a policy that
# carries BOTH kinds of section, a classifier verdict that ignores this -- an own-
# property section true because its label resembles the damaged property, the
# custody section false -- is not applied: both stay candidates until the interest
# is confirmed. Decided from the claim evidence (evidence_reconcile.
# property_interest) and the sections' own wording; a policy of one kind, or a loss
# whose evidence names no other owner, is never touched.
_LIABILITY_WORDING = re.compile(
    r"liabilit(?!\w*\s+(?:is\s+|shall\s+be\s+|will\s+be\s+)?(?:limited|restricted))|"
    r"third[\s-]*part(?:y|ies)|care\s*(?:,|&|and)?\s*custody|\bcustody\b|legal\s+costs|negligen|"
    r"indemnif\w*\s+(?:the\s+)?insured\s+against", re.I)
_OTHERS_EXTENSION = re.compile(
    r"held\s+in\s+trust|in\s+trust\s+or\s+on\s+commission|for\s+which\s+the\s+insured\s+is\s+"
    r"(?:responsible|liable)|property\s+of\s+others|others['’]?\s+property|customers?['’]?\s+"
    r"(?:goods|property|vehicles?)", re.I)
INTEREST_NOTE = "INSURED_INTEREST_UNRESOLVED"


def section_exposure(ps: Dict[str, Any], section: Any) -> Tuple[str, bool]:
    """('liability' | 'first_party', the section's own wording extends to others'
    property) -- from the section's cover wording and its coverage rows' labels.
    A section's LIMIT terms are not read: 'liability is limited to' is a limit."""
    key = _norm_name(section)
    texts = [str(section or "")]
    for t in ps.get("section_terms") or []:
        if isinstance(t, dict) and _norm_name(t.get("section")) == key \
                and str(t.get("kind") or "").lower() in ("cover_wording", "qualifier", ""):
            texts.append(str(t.get("text") or ""))
    for lk in _COVERAGE_LISTS:
        for r in ps.get(lk) or []:
            if isinstance(r, dict) and _norm_name(r.get("section")) == key:
                texts.append(str(r.get("description") or r.get("claim_type") or r.get("name") or ""))
    txt = " ".join(texts)
    return ("liability" if _LIABILITY_WORDING.search(txt) else "first_party",
            bool(_OTHERS_EXTENSION.search(txt)))


def apply_interest_gate(ps: Dict[str, Any], fields: Dict[str, Any]) -> List[str]:
    """Hold the coverage verdicts that depend on an unresolved insured interest.
    Mutates `ps` (the merged COPY the selection reads); returns the surveyor notes."""
    from backend.rag.evidence_reconcile import INTEREST_KEY
    line = str((fields or {}).get(INTEREST_KEY) or "").strip()
    if not line:
        return []
    secs: Dict[str, Tuple[str, bool]] = {}
    for lk in _COVERAGE_LISTS:
        for r in ps.get(lk) or []:
            if isinstance(r, dict) and _norm_name(r.get("section")):
                secs.setdefault(_norm_name(r["section"]), section_exposure(ps, r["section"]))
    if not {"liability", "first_party"} <= {e for e, _x in secs.values()}:
        return []
    held = 0
    for lk in _COVERAGE_LISTS:
        for r in ps.get(lk) or []:
            if not isinstance(r, dict) or r.get("selected") is True:
                continue
            exp, extends = secs.get(_norm_name(r.get("section")), ("", False))
            v = _verdict(r)
            if exp == "first_party" and not extends and v == "true":
                r["applies_to_loss"] = "uncertain"
                r["relevance"] = ("insured interest unresolved: an own-property section, and the "
                                  "affected property is recorded as another party's")
            elif exp == "liability" and v == "false":
                r["applies_to_loss"] = "uncertain"
                r["relevance"] = ("insured interest unresolved: property held for another party may "
                                  "fall under this liability / custody section; its trigger requires "
                                  "confirmation")
            else:
                continue
            held += 1
    if not held:
        return []
    return ["%s: %s - %d coverage row(s) of the own-property and liability sections require "
            "confirmation" % (INTEREST_NOTE, line.replace(";", ","), held)]


# ── What a Sum Insured row's FIGURE is ──────────────────────────────────────
# A schedule row's own label may say only "Machinery Breakdown"; the section's
# printed term beside it says "Total Asset Value ... INR X (Liability is limited
# to Rs. Y for AOA/AOY)". Y is then a LIMIT of indemnity, never a sum insured and
# never part of a total, and X is the declared value -- both kept, each labelled.
_LIMIT_CTX = re.compile(
    r"\b(?:AOA|AOY)\b|any\s+one\s+(?:accident|occurrence|event|loss|claim)|limit\s+of\s+"
    r"(?:indemnity|liability)|liabilit\w*\s+(?:is\s+|shall\s+be\s+|will\s+be\s+)?(?:limited|"
    r"restricted)|\blimited\s+to\b|per\s+(?:accident|occurrence|event)\b", re.I)
_DECLARED_VALUE = re.compile(
    r"((?:total\s+)?(?:asset|declared|replacement|reinstatement)\s+value[^:\d\n]{0,40}?)\s*[:\-]?\s*"
    r"(?:inr|rs\.?|₹)?\s*(\d[\d,]{4,}(?:\.\d+)?)", re.I)
_SI_OWN_LABEL = re.compile(r"\bsum\s+insured\b|\bS\.\s*I\.|\bfirst\s+loss\b", re.I)
_MONEY_FIG = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?![\d,])|(?<![\d.,])\d{5,}(?:\.\d+)?(?![\d,])")
LIMIT_KINDS = ("limit", "declared_value")


def type_si_rows(ps: Dict[str, Any]) -> None:
    """Type every Sum Insured row whose figure its own label or its section's printed
    term states as a LIMIT (value_kind 'limit', value_type its words); add the
    declared value that term prints beside it. Mutates the merged COPY."""
    rows = ps.get("sum_insured_rows")
    if not isinstance(rows, list):
        return
    terms = [t for t in ps.get("section_terms") or [] if isinstance(t, dict)]
    extra: List[Dict[str, Any]] = []
    for r in rows:
        if not isinstance(r, dict) or r.get("value_type"):
            continue
        desc = str(r.get("description") or "")
        amt = _amount_value(r.get("amount"))
        if not amt or _SI_OWN_LABEL.search(desc) or str(r.get("value_kind") or "") == "sub_limit":
            continue
        sec = _norm_name(r.get("section"))
        for txt in [desc] + [str(t.get("text") or "") for t in terms
                             if _norm_name(t.get("section")) == sec]:
            hit = next((m for m in _MONEY_FIG.finditer(txt)
                        if _amount_value(m.group(0)) == amt
                        and _LIMIT_CTX.search(txt[max(0, m.start() - 60):m.end() + 40])
                        and not re.search(r"value[^\d]{0,20}$", txt[max(0, m.start() - 35):m.start()], re.I)),
                       None)
            if not hit:
                continue
            r["value_kind"] = "limit"
            r["value_type"] = si_value_type({"value_kind": "limit",
                                             "description": txt[max(0, hit.start() - 60):hit.end() + 40]})
            dm = _DECLARED_VALUE.search(txt)
            if dm and _amount_value(dm.group(2)) not in (None, amt):
                extra.append({"description": re.sub(r"\s+", " ", dm.group(1)).strip(" ,(:"),
                              "amount": dm.group(2), "section": r.get("section", ""),
                              "level": r.get("level", 1), "value_kind": "declared_value",
                              "value_type": "declared value", "source_file": r.get("source_file", ""),
                              "source_pages": r.get("source_pages", ""),
                              "applies_to_loss": r.get("applies_to_loss"),
                              "relevance": ("the declared value printed beside the section's limit"
                                            + ("; " + str(r["relevance"]) if r.get("relevance") else ""))})
            break
    seen = {(_norm_name(x.get("section")), _amount_value(x.get("amount"))) for x in rows if isinstance(x, dict)}
    for e in extra:
        k = (_norm_name(e["section"]), _amount_value(e["amount"]))
        if k not in seen:
            seen.add(k)
            rows.append(e)


# What a policy row IS, decided from its list, its value kind and its own
# LABEL -- never from the size of its figure. Metadata for provenance: the
# decision itself stays with si_decision / policy_decision (a liability limit
# is the applicable one when the claim is a liability claim).
_CT_LABEL = (
    (re.compile(r"annual\s+(?:estimated|estimate|aggregate|carry(?:ing)?)", re.I), "ANNUAL_ESTIMATED_LIMIT"),
    (re.compile(r"liabilit", re.I), "LIABILITY_LIMIT"),
    (re.compile(r"\bany\s+one\s+(?:claim|loss|event|accident|occurrence|transit)|\bper\s+(?:claim|loss|event|transit)", re.I), "CLAIM_LIMIT"),
)
_CT_LIST = {"excess": "EXCESS", "addon_covers": "ADDON", "clauses": "CLAUSE",
            "warranties": "WARRANTY", "conditions": "CONDITION", "exclusions": "EXCLUSION",
            "covers": "COVER"}


def candidate_type(row: Dict[str, Any], list_key: str) -> str:
    """SI / SECTION_SI / SUBLIMIT / ADDON_LIMIT / LIABILITY_LIMIT / CLAIM_LIMIT /
    ANNUAL_ESTIMATED_LIMIT / EXCESS / DEDUCTIBLE / CLAUSE / WARRANTY /
    CONDITION / EXCLUSION / COVER / ADDON / OTHER."""
    label = " ".join(str(row.get(k) or "") for k in ("description", "name", "claim_type", "text"))
    if list_key == "excess":
        return "DEDUCTIBLE" if re.search(r"deductible", label, re.I) else "EXCESS"
    if list_key in _CT_LIST:
        return _CT_LIST[list_key]
    if list_key not in ("sum_insured", "sum_insured_rows"):
        return "OTHER"
    for rx, t in _CT_LABEL:
        if rx.search(label):
            return t
    if is_si_total(row):
        return "TOTAL"
    vk = str(row.get("value_kind") or "").lower()
    if str(row.get("section") or "").strip() == _ADDON_SI_SECTION:
        return "ADDON_LIMIT"
    if vk in ("sub_limit", "loi", "first_loss", "percentage_limit"):
        return "SUBLIMIT"
    return "SECTION_SI" if _si_level(row) <= 0 else "SI"


# An "excess" row the extraction filed there although its own wording names
# ANOTHER role (an extension trigger, co-insurance, depreciation, premium,
# escalation, a liability restriction) and never says excess / deductible.
# "in excess of 3% of claim amount" is a THRESHOLD phrase (an extension's
# trigger), not the word excess naming a deductible.
_EXCESS_WORD_RE = re.compile(r"(?<!\bin\s)\bexcess\b|\bdeductible\b|\bfranchise\b|"
                             r"first\s+(?:rs\.?|inr|₹)?\s*[\d,]+.*\beach\b", re.I)
_OTHER_ROLE_RE = re.compile(
    r"(co-?\s*insurance|depreciation|premium|escalation|brokerage|discount|loading|"
    r"architects?|surveyors?|consulting\s+engineers?|debris\s+removal|"
    r"liabilit\w*\s+(?:of\s+the\s+company\s+)?(?:will\s+be\s+)?(?:restricted|limited))", re.I)


def excess_misclassified(row: Dict[str, Any]) -> str:
    """'' for a genuine excess / deductible row; else the role its own
    wording names (the row is then a candidate, never the excess)."""
    txt = " ".join(str(row.get(k) or "") for k in ("claim_type", "text"))
    if _EXCESS_WORD_RE.search(txt):
        return ""
    m = _OTHER_ROLE_RE.search(txt)
    return m.group(1).strip().lower() if m else ""


def excess_conflicts(rows: List[Dict[str, Any]]) -> List[str]:
    """EXCESS_CONFLICT notes: two APPLICABLE excess rows for the same section
    and claim type stating different wording. Both stay printed; which one
    governs is the surveyor's call, never picked here."""
    groups: Dict[Tuple[str, str], set] = {}
    for r in rows:
        k = (_norm_name(r.get("section")), _norm_name(r.get("claim_type")))
        groups.setdefault(k, set()).add(re.sub(r"\s+", " ", str(r.get("text") or "")).strip())
    return ["EXCESS_CONFLICT: %s states %d different applicable excess provisions: %s"
            % (k[1] or k[0] or "the policy", len(v), " / ".join(sorted(v)))
            for k, v in groups.items() if len(v) > 1]


def policy_selection_entry(row: Dict[str, Any], list_key: str, decision: str,
                           reason: str) -> Dict[str, Any]:
    """Provenance of one report-facing policy decision: what, from where
    (document, pages, section), classified how, decided how and why.
    Surveyor-only (fields['_policy_selection']); never printed."""
    return {"list": list_key, "candidate_type": candidate_type(row, list_key),
            "name": _named_item(row) or str(row.get("description") or row.get("text")
                                            or row.get("claim_type") or "").strip(),
            "amount": str(row.get("amount") or row.get("limit") or "").strip(),
            "section": str(row.get("section") or "").strip(),
            "value_kind": str(row.get("value_kind") or "").strip(),
            **({"value_type": str(row["value_type"]).strip()} if row.get("value_type") else {}),
            # an excess clause's own category ('Other than AOG', a named class of
            # property): the inventory line keeps it beside the figure
            **({"claim_type": _ws(row.get("claim_type"))} if list_key == "excess"
               and _ws(row.get("claim_type")) else {}),
            "source_file": str(row.get("source_file") or "").strip(),
            "source_pages": str(row.get("source_pages") or "").strip(),
            "decision": decision, "reason": str(reason or "").strip()[:200],
            "wording": str(row.get('text') or '').strip(),
            # The section's own policy terms the relevance stage was shown
            # for this row, each with its document and pages (doc_repo
            # rejudge_policy_relevance). Absent when none were extracted.
            **({"evidence": list(row["section_evidence"])}
               if row.get("section_evidence") else {})}


def _ws(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


_SI_LIMIT_WORDS = [
    (re.compile(r"\bAOA\b.*\bAOY\b|any\s+one\s+accident.*any\s+one\s+year", re.I),
     "limit, any one accident / any one year"),
    (re.compile(r"\bAOA\b|any\s+one\s+(?:accident|occurrence|event|loss)", re.I), "limit, any one accident"),
    (re.compile(r"\bAOY\b|any\s+one\s+year|per\s+(?:year|annum)|\baggregate\b", re.I), "aggregate limit"),
    (re.compile(r"\blocation\b", re.I), "location limit"),
]


def si_value_type(entry: Dict[str, Any]) -> str:
    """What a recorded Sum Insured / limit value IS, in plain words, from the
    row's own type and its printed label -- never inferred from the amount:
    sum insured, declared value, sub-limit, limit (any one accident / any one
    year / aggregate / location), limit of liability."""
    if str(entry.get("value_type") or "").strip():
        return str(entry["value_type"]).strip()        # typed from the policy's own term
    kind = str(entry.get("value_kind") or "").strip().lower()
    label = " ".join(str(entry.get(k) or "") for k in ("name", "description", "section"))
    if re.search(r"\bdeclared\s+value\b|\bdeclaration\b", label, re.I):
        return "declared value"
    if kind in ("sub_limit", "sublimit") or re.search(r"\bsub[\s-]*limit\b|\bextension\b", label, re.I):
        return "sub-limit"
    if kind in ("limit", "limit_of_indemnity", "limit_of_liability") or re.search(r"\blimit", label, re.I):
        for rx, words in _SI_LIMIT_WORDS:
            if rx.search(label):
                return words
        return "limit of liability" if re.search(r"liabilit", label, re.I) else "limit"
    return "sum insured" if kind in ("main_si", "") else kind.replace("_", " ")


def policy_reference_values(selection) -> str:
    """The Sum Insured values the policy records whose applicability to THIS loss
    is unresolved: one plain line each (section, item, figure), never a file name
    and never a machine state. Extraction and applicability are separate: a
    value the selection could not decide stays visible, labelled, rather than
    disappearing. Excess provisions have their own inventory (excess_projection)."""
    lines: List[str] = []
    for entry in selection or []:
        if (not isinstance(entry, dict) or entry.get("decision") != UNCERTAIN
                or entry.get("list") != "sum_insured"):
            continue
        name, sec, amt = _ws(entry.get("name")), _ws(entry.get("section")), _ws(entry.get("amount"))
        if not (name or amt):
            continue
        label = (f"{sec} — {name}" if sec and name and _norm_name(sec) not in _norm_name(name)
                 else name or sec)
        label = f"{label} ({si_value_type(entry)})"
        line = f"{BULLET} {label}: {fmt_money(amt) or amt}" if amt else f"{BULLET} {label}"
        if line not in lines:
            lines.append(line)
    return "\n".join(lines)


# ── The excess: what applies, and every provision the policy records ──────────
# Two different things, never one field. APPLICABLE excess is a decision (an
# explicit verdict, the surveyor, or the v2 derivation) and lives where it always
# did: policy_excess / deductible_excess (Engineering), fire_excess_rows (Fire).
# The RECORDED excess provisions are documentary: every clause located in a
# contract document's own text (doc_repo excess_candidates, deterministic) plus
# every clause the structured reader returned without a decision. They ALWAYS
# print (policy_excess_inventory), decided or not; nothing here decides
# applicability and no clause is chosen to fill a blank: with no decision,
# applicable_excess says the applicability requires confirmation.
EXCESS_REQUIRES_CONFIRMATION = "Requires confirmation"
EXCESS_KEYS = ("policy_excess_candidates", "policy_excess_inventory", "applicable_excess")


def _clause_signature(text: Any) -> Tuple[str, ...]:
    """The figures a clause prints (amounts, percentages): two readings of ONE
    printed clause share them whatever their wording or currency marker."""
    t = re.sub(r"(?<=\d),(?=\d)", "", str(text or ""))
    return tuple(sorted({re.sub(r"\s+", "", m) for m in re.findall(r"\d+(?:\.\d+)?\s*%?", t)}))


_CLAUSE_GENERIC = frozenset(
    "rs inr rupees rupee ten thousand lakh lakhs crore crores hundred five one two three four six seven eight "
    "nine excess excesses deductible deductibles deduct claim claims each every and the of for any loss losses "
    "subject minimum maximum min max first amount policy under this which whichever higher lower less per event "
    "occurrence applicable apply applies shall will insured indemnified respect arising out from with all "
    "perils peril such covered cover in on to be is are by or as at an a whole standard general".split())


def _scope_words(text: Any) -> set:
    return {w for w in re.findall(r"[a-z]+", str(text or "").lower()) if len(w) > 2 and w not in _CLAUSE_GENERIC}


def _same_clause(a: Any, b: Any, b_label: Any = "") -> bool:
    """Two readings of ONE excess provision: the same printed figures AND the same scope
    ('5% of each claim, min 10,000' is not '5% ... of Act of God perils, min 10,000').
    A scoped and an unscoped provision are two provisions; equal figures alone never
    identify a clause."""
    sig = _clause_signature(a)
    if not sig or sig != _clause_signature(b):
        return False
    sa, sb = _scope_words(a), _scope_words(" ".join(x for x in (str(b_label or ""), str(b or "")) if x))
    if not sa or not sb:
        return not sa and not _scope_words(b)
    return len(sa & sb) / len(sa | sb) >= 0.6


def undecided_general_excess(fields: Dict[str, Any], decided: List[Dict[str, Any]]) -> List[str]:
    """Excess provisions the policy prints in its own text (policy_engine/excess.py) that
    no decision reached and that name NO scope -- no section, peril, interest or category
    ('Excess of 5% of each claim, subject to a minimum of INR 10,000'): on its face such a
    provision applies to every claim, so a decided provision is never printed alone
    beside it. Each is a clause as printed; [] when there is none."""
    import json as _json
    out: List[str] = []
    for r in _json_rows_any(fields.get("policy_excess_candidates")):
        if not (isinstance(r, dict) and r.get("candidate_id") and r.get("condition")
                and r.get("applicability_state") == "REQUIRES_CONFIRMATION"):
            continue
        if any(_ws(r.get(k)) for k in ("label", "peril", "interest", "policy_section", "section_ref")):
            continue
        if _scope_words(r["condition"]):
            continue
        if any(_same_clause(r["condition"], d.get("text") or d.get("wording"), d.get("claim_type"))
               for d in decided if isinstance(d, dict)):
            continue
        c = _ws(r["condition"])
        if c not in out:
            out.append(c)
    return out


def excess_section(row: Dict[str, Any]) -> str:
    """The section a recorded excess provision belongs to, as printed and short:
    its own reference ('Sec I', 'SECTION III - Machinery Breakdown'), else the
    heading it sat under, cut at its first colon."""
    ref = _ws(row.get("section_ref"))
    if ref:
        return ref
    sec = _ws(row.get("policy_section")).split(":")[0].strip()
    return sec if len(sec) <= 60 else " ".join(sec[:60].split()[:-1])


def _excess_sec_id(section: Any) -> str:
    """'Section I - Material Damage' / 'Sec I' / 'SECTION I' -> 'I'; any other
    heading normalised; '' when none."""
    # (word boundaries built without a backslash-b literal, which an editor once
    # turned into a backspace character here)
    m = re.search(r"(?<![A-Za-z])(?:sections?|sec\.?|part)\s+([IVXLC]{1,6}|\d{1,2}[A-Z]?)(?![A-Za-z0-9])", str(section or ""), re.I)
    return m.group(1).upper() if m else _norm_name(section)


def _excess_line(section: str, label: str, text: str) -> str:
    text = _ws(text)
    if label and _norm_name(label) not in _norm_name(text):
        text = f"{label}: {text}"
    if section and _norm_name(section) not in _norm_name(text):
        text = f"{section} — {text}"
    return f"{BULLET} {text}"


def excess_inventory_lines(record: List[Dict[str, Any]]) -> List[str]:
    """One plain line per distinct recorded excess provision. A clause the
    policy prints twice (the schedule and the wording, '1 %' and '1%') prints
    once; the same figures under two sections, or under two named categories of
    one section ('For India claims' / 'For USA claims'), stay two lines."""
    lines: List[str] = []
    seen: List[Tuple[str, str, str]] = []
    for r in record:
        sec, cond = _norm_name(excess_section(r)), str(r.get("condition") or "")
        label = _norm_name(r.get("label"))
        dup = False
        for s2, c2, l2 in seen:
            # the same clause = same figures AND same scope (never figures alone: the
            # schedule's 'each claim' deductible is not the wording's Act-of-God clause)
            if s2 == sec and _same_clause(cond, c2) and (not label or not l2 or label == l2):
                dup = True
                break
        if dup:
            continue
        seen.append((sec, cond, label))
        ln = _excess_line(excess_section(r), "", r.get("condition"))
        if ln not in lines:
            lines.append(ln)
    return lines


def recorded_excess_candidates(source_file: str, pages: List[dict]) -> List[dict]:
    """Read documentary candidates through the existing policy adapter boundary."""
    from backend.policy_engine import adapter
    return adapter.recorded_excess_candidates(source_file, pages)


def project_excess(repo: Dict[str, Any], fields: Dict[str, str], prov: Dict[str, Any]) -> None:
    """Applicable excess vs the recorded excess inventory, for both engines and
    both departments. Mutates in place; owned (v2) and protected values are never
    rewritten: they ARE decisions."""
    import json as _json
    from backend.policy_engine import engine_version as _pe_version
    v2 = _pe_version() == "v2"
    fire = repo.get("_profile") == "fire"
    docs = repo.get("documents") or {}
    found: List[Dict[str, Any]] = []
    for fn in sorted(_schedule_docs(repo)):
        for r in (docs.get(fn) or {}).get("excess_candidates") or []:
            if isinstance(r, dict) and r.get("condition"):
                found.append(dict(r))
    selection = [e for e in _json_rows_any(fields.get("_policy_selection"))
                 if isinstance(e, dict) and e.get("list") == "excess"]
    reader_only: List[Tuple[str, str, str]] = []       # (section, label, wording) never decided
    if fire:
        decided = bool(_json_rows_any(fields.get("fire_excess_rows")))
    else:
        pe = str(fields.get("policy_excess") or "").strip()
        src = str((prov.get("policy_excess") or {}).get("source") or "").lower()
        if pe and not v2 and src not in _PROTECTED_SOURCES and src != "repo:policy_structure":
            # A reader / regex list of EVERY clause is not the applicable excess
            # (no verdict chose it): it joins the recorded provisions instead.
            reader_only += [("", "", ln.lstrip("•➤◦-* ").strip())
                            for ln in re.sub(r"</?b>", "", pe).splitlines() if ln.strip()]
            fields.pop("policy_excess", None)
            prov.pop("policy_excess", None)
            pe = ""
        decided = bool(pe)
        if not v2 and not _is_protected(prov, "deductible_excess"):
            # The deductible is the applicable excess, never a clause picked to
            # fill the row: every applicable clause, or nothing.
            app = [_ws(e.get("wording") or e.get("name")) for e in selection
                   if e.get("decision") == APPLICABLE and e.get("printed")]
            app = [a for a in dict.fromkeys(app) if a]
            if decided and app:
                fields["deductible_excess"] = (app[0] if len(app) == 1
                                               else "\n".join(f"{BULLET} {a}" for a in app))
                prov["deductible_excess"] = {"source": "repo:policy_structure"}
            elif decided and src in _PROTECTED_SOURCES:
                pass
            else:
                fields.pop("deductible_excess", None)
                prov.pop("deductible_excess", None)
    # Every provision the structured reader returned is a RECORDED provision,
    # whatever its decision (the decision is its state, never its absence).
    _state_of = {APPLICABLE: "APPLICABLE", NOT_APPLICABLE: "NOT_APPLICABLE"}
    reader_only = [(sec, label, text, "REQUIRES_CONFIRMATION") for sec, label, text in reader_only]
    for e in selection:
        _sec, _txt = _ws(e.get("section")), _ws(e.get("wording") or e.get("name"))
        # the clause's own category, without the section it repeats ('Sec I -
        # Other than AOG' -> 'Other than AOG'); none when it only names the section
        _lbl = re.sub(r"^\s*(?:" + re.escape(_sec) + r")\s*[-–—:]?\s*", "", _ws(e.get("claim_type")),
                      flags=re.I) if _sec else _ws(e.get("claim_type"))
        if not _lbl or _norm_name(_lbl) in _norm_name(_sec) or _norm_name(_lbl) in _norm_name(_txt):
            _lbl = _ws(e.get("name")) if _ws(e.get("name")) != _txt else ""
        reader_only.append((_sec, _lbl, _txt, _state_of.get(e.get("decision"), "REQUIRES_CONFIRMATION")))
    # Equal figures alone do not identify a clause. The section and source must
    # agree too; conflicting readings remain unresolved rather than first-wins.
    for r in found:
        sid = _excess_sec_id(excess_section(r))
        source = _ws(r.get("source_file"))
        decisions = {e.get("decision") for e in selection
                     if _same_clause(r.get("condition"), e.get("wording") or e.get("name"), e.get("claim_type"))
                     and _excess_sec_id(e.get("section")) == sid
                     and not (source and _ws(e.get("source_file"))
                              and source != _ws(e.get("source_file")))}
        st = next(iter(decisions)) if len(decisions) == 1 else None
        r["applicability_state"] = _state_of.get(st, "REQUIRES_CONFIRMATION")
    # a reader row is a located clause read again only when its figures, its scope
    # AND its section agree: the same figures under another section, or for another
    # peril, are another provision
    located = [(_excess_sec_id(excess_section(r)), r.get("condition")) for r in found]
    extra = []
    for sec, label, text, state in reader_only:
        sig, sid = _clause_signature(text), _excess_sec_id(sec)
        again = bool(sig) and any(_same_clause(lcond, text, label) and (not sid or not lsid or lsid == sid)
                                  for lsid, lcond in located)
        if text and not again and not any(x[:3] == (sec, label, text) for x in extra):
            extra.append((sec, label, text, state))
    src = {"source": "repo:excess_inventory"}
    record = found + [{"source": "policy_structure", "policy_section": sec, "label": label or None,
                       "condition": (f"{label}: {text}" if label and _norm_name(label) not in _norm_name(text)
                                     else text),
                       "applicability_state": state}
                      for sec, label, text, state in extra]
    # Every recorded provision prints, decided or not: the inventory is what the
    # policy says, the applicable excess what applies to THIS loss.
    lines = excess_inventory_lines(record)
    values = {"policy_excess_candidates": _json.dumps(record, ensure_ascii=False) if record else "",
              "policy_excess_inventory": "\n".join(lines),
              "applicable_excess": EXCESS_REQUIRES_CONFIRMATION if lines and not decided else ""}
    for key, val in values.items():
        if _is_protected(prov, key):
            continue
        if val:
            fields[key] = val
            prov[key] = dict(src, status="RECORDED_IN_DOCUMENT")
        else:
            fields.pop(key, None)
            prov.pop(key, None)
    if found or selection or reader_only:
        # The repo decided the excess (or that it requires confirmation): a blank
        # policy_excess is a decision, never a hole for a fallback writer to fill.
        fields["_excess_decision"] = "repo"


def _json_rows_any(v: Any) -> list:
    import json as _json
    try:
        rows = _json.loads(v) if isinstance(v, str) else v
    except (ValueError, TypeError):
        return []
    return rows if isinstance(rows, list) else []


def project_policy_references(repo: Dict[str, Any], fields: Dict[str, str],
                              prov: Dict[str, Any]) -> None:
    """The documentary policy values beside the applicability decision, after
    either engine wrote it: unresolved Sum Insured rows, the excess inventory."""
    if not _is_protected(prov, "policy_reference_values"):
        val = policy_reference_values(_json_rows_any(fields.get("_policy_selection")))
        if val:
            fields["policy_reference_values"] = val
            prov["policy_reference_values"] = {"source": "repo:policy_structure",
                                               "status": "RECORDED_IN_DOCUMENT"}
        else:
            fields.pop("policy_reference_values", None)
            prov.pop("policy_reference_values", None)
    project_excess(repo, fields, prov)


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
_SI_NIL_RE = re.compile(
    r"^\s*(?:(?:rs\.?|inr|₹)\s*)?"
    r"(?:nil|none|n\.?\s*/?\s*a\.?|not\s+applicable|not\s+covered|"
    r"0(?:[.,]0+)?|-|—)\s*$",
    re.I)

# A schedule cell that states a BASIS or a wording instead of a figure
# ("Market Value", "Reinstatement Value", "As per policy"). It is neither a
# monetary sum insured nor a blank: it never enters the table as a value, and
# it reaches the surveyor as a Sum Insured candidate saying what it is.
_SI_WORDING_RE = re.compile(
    r"^\s*(?:market\s+value|reinstatement(?:\s+value)?|agreed\s+value|"
    r"book\s+value|declared\s+value|as\s+per\s+(?:policy|schedule)|"
    r"first\s+loss(?:\s+basis)?)\b.{0,40}$", re.I)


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


def si_heading_has_children(rows: List[Dict[str, Any]], i: int, is_head) -> bool:
    """Does the heading at rows[i] still have a real row UNDER it -- anywhere
    before the next heading at the same or a shallower depth? Checking every
    later row printed an unengaged section's heading whenever any LATER
    section kept a row; checking only the next row collapsed
    Section -> subsection -> item. ONE rule, build time and render time."""
    # Schedules print sections AND subsections at level 0, so depth alone
    # cannot bound a heading's scope: a same-depth heading ends it only when it
    # belongs to a DIFFERENT section label (an unlabelled or same-labelled one
    # is taken as a subsection of this heading).
    lv = _si_level(rows[i])
    sec = _norm_name(rows[i].get("section"))
    for n in rows[i + 1:]:
        if is_head(n):
            nsec = _norm_name(n.get("section"))
            if _si_level(n) <= lv and nsec and nsec != sec:
                return False
            continue
        return True
    return False


_SI_TOTAL_RE = re.compile(r"^\s*(?:grand\s+|sub[\s-]*)?total\b", re.I)


def is_si_total(r: Dict[str, Any]) -> bool:
    """A schedule TOTAL line ('Total', 'Total Sum Insured', 'Grand Total'):
    arithmetic over other rows, never a section's own Sum Insured."""
    return bool(_SI_TOTAL_RE.match(str(r.get("description") or "")))


def si_section_value(r: Dict[str, Any]) -> bool:
    """A SECTION row that is itself this loss's Sum Insured: it carries a
    genuine monetary figure (is_si_amount) and was decided applicable
    (si_decision -> applies_to_loss) or selected by the surveyor. A schedule
    often prints a section's figure on the section line with no sub-row under
    it ("3. Money Insurance ... 3,00,000"); dropping that line as a childless
    heading lost the one Sum Insured the claim is measured against. Build
    time AND render time."""
    if not is_si_amount(r.get("amount")) or is_si_total(r):
        return False
    if r.get("selected") is True:
        return True
    v = r.get("applies_to_loss")
    return v is True or (isinstance(v, str) and v.strip().lower() in ("true", "yes", "1"))


# -----------------------------------------------------------------------------
# REPORT-FACING POLICY SELECTION
#
# Extraction keeps EVERYTHING (5.5: evidence fails open). What reaches the
# client's report is a strict, claim-specific subset decided HERE, in one place,
# and written into the fields the Report Builder and BOTH renderers read - no
# consumer re-reads raw policy text or rebuilds a list of its own.
#
#   dedupe boilerplate -> claim-aware SECTION GATING -> fail-closed item
#   relevance -> materiality ranking -> cap
#
# The cap is a CEILING, never a target: a list with two relevant provisions
# prints two, a list with none prints none. Nothing is deleted - everything held
# back stays in the policy structure and is offered as a candidate with its
# reason. Sum Insured is NOT capped and is NOT governed by this rule (see
# _build_si_rows): a declared schedule value in an applicable section is
# mandatory structured policy data, not an optional provision.
# -----------------------------------------------------------------------------
POLICY_REPORT_ITEM_CAP = 6          # report-facing ceiling per optional list


def policy_item_cap() -> int:
    """The one configurable ceiling, read at call time so a deployment can
    change POLICY_REPORT_ITEM_CAP without a code change. 0 = no cap."""
    raw = str(os.getenv("POLICY_REPORT_ITEM_CAP", "") or "").strip()
    if not raw:
        return POLICY_REPORT_ITEM_CAP
    try:
        return max(0, int(raw))
    except ValueError:
        return POLICY_REPORT_ITEM_CAP


# Every list whose rows carry a section label and a relevance verdict.
_SECTIONED_LISTS = ("sum_insured_rows", "excess", "addon_covers",
                    "clauses", "warranties", "conditions", "exclusions")
# The rows that say a section RESPONDS to this loss.
_COVERAGE_LISTS = ("sum_insured_rows", "excess", "addon_covers")


def applicable_sections(ps: Dict[str, Any]) -> Tuple[set, bool]:
    """Which POLICY SECTIONS bear on this claim. Returns (sections, active).

    Evidence-driven, never keyword matching: a section is applicable when the
    claim-aware relevance pass (doc_repo rule 13, judged against the reported
    cause and the affected property) tied at least ONE of that section's own
    rows to this loss. A multi-section package policy therefore stops
    contributing its unrelated sections, while a single-section policy and a
    policy no verdict ever reached are left alone - gating that has no evidence
    to act on does nothing (`active` False) rather than emptying the report.
    """
    sections: set = set()
    applicable: set = set()
    for lk in _SECTIONED_LISTS:
        for r in ps.get(lk) or []:
            if not isinstance(r, dict):
                continue
            sec = _norm_name(r.get("section"))
            if not sec:
                continue
            sections.add(sec)
            # Applicability is decided by the COVERAGE rows - the sums insured,
            # the add-on covers and the excess that would respond - not by the
            # wording lists. A stray true verdict on one boilerplate condition
            # must not pull an entire unengaged section of a package policy
            # into the report.
            if lk in _COVERAGE_LISTS and _relevant(r, lk):
                applicable.add(sec)
    if len(sections) < 2 or not applicable:
        return set(), False
    return applicable, True


def _section_ok(row: Dict[str, Any], applicable: set, active: bool) -> bool:
    """A row whose section is not applicable to this claim never reaches the
    report. A row with NO section is not gated - absent structure is not a
    verdict."""
    if not active:
        return True
    sec = _norm_name(row.get("section"))
    return (not sec) or sec in applicable


def _dedupe_items(items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Collapse repeated boilerplate WITHIN one policy list (a package policy
    reprints the same condition under every section). Headings are structure
    and are never collapsed. Returns (kept, dropped_count)."""
    seen: set = set()
    out: List[Dict[str, Any]] = []
    dropped = 0
    for r in items:
        if not isinstance(r, dict):
            continue
        if str(r.get("kind") or "").strip().lower() == "heading":
            out.append(r)
            continue
        key = _norm_name(_named_item(r))[:160]
        if not key:
            out.append(r)
            continue
        if key in seen:
            dropped += 1
            continue
        seen.add(key)
        out.append(r)
    return out, dropped


_TERM_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "have", "been", "were",
    "will", "shall", "any", "all", "into", "under", "over", "such", "than",
    "insured", "insurer", "policy", "claim", "loss", "damage", "damages",
    "cover", "covered", "coverage", "amount", "value", "report", "survey",
    "date", "site", "item", "items", "work", "works", "total", "rupees",
}


def _claim_terms(fields: Dict[str, str]) -> set:
    """Content words describing THIS claim - the cause, the peril and the
    affected property. Used only to RANK provisions that already passed the
    fail-closed relevance gate; never to include or exclude one."""
    txt = " ".join(str(fields.get(k) or "") for k in (
        "affected_item_name", "item_description", "cause_of_loss",
        "nature_of_loss", "nature_and_extent_of_damages", "type_of_loss",
        "incident_in_brief", "ila_occurrence", "our_observations"))
    return {w for w in re.findall(r"[a-z]{4,}", txt.lower())
            if w not in _TERM_STOP}


def _materiality(row: Dict[str, Any], terms: set) -> float:
    """How material an already-relevant provision is to THIS claim. Higher
    ranks first when more provisions qualify than the report may carry."""
    words = set(re.findall(r"[a-z]{4,}", _norm_name(_named_item(row))))
    score = 2.0 * len(words & terms)
    if str(row.get("relevance") or "").strip():
        score += 0.5                      # the pass said WHY it applies
    if str(row.get("match_status") or "") in ("exact", "strong"):
        score += 0.5                      # confirmed against the catalogue
    if str(row.get("limit") or "").strip():
        score += 0.5                      # carries a monetary consequence
    return score


def _rank_and_cap(eligible: List[Tuple[int, Dict[str, Any]]], terms: set,
                  cap: int) -> Tuple[set, List[Tuple[int, Dict[str, Any]]]]:
    """(indices to print, entries held back by the cap).

    Ranking is by claim materiality; ties keep the POLICY'S OWN ORDER, so the
    same evidence always produces the same report (repeated prefetch is
    idempotent). The cap never pads: fewer eligible than the cap prints fewer.
    """
    if cap <= 0 or len(eligible) <= cap:
        return {i for i, _ in eligible}, []
    ordered = sorted(eligible, key=lambda t: (-_materiality(t[1], terms), t[0]))
    chosen = {i for i, _ in ordered[:cap]}
    return chosen, [t for t in eligible if t[0] not in chosen]


def _note_list(items: List[str], limit: int = 4) -> str:
    """Diagnostics name a few examples and COUNT the rest. A discrepancy note
    is read by a surveyor in a panel, not a dump of the whole policy."""
    items = [i for i in items if str(i).strip()]
    head = "; ".join(str(i)[:120] for i in items[:limit])
    if len(items) > limit:
        head += " and %d more" % (len(items) - limit)
    return head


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
    # Claim-aware SECTION GATING, decided from the relevance pass's own
    # verdicts (see applicable_sections) - a package policy's unrelated
    # sections stop contributing, without any keyword matching.
    _app, _act = applicable_sections(ps)
    _si_ctx = si_context(ps)
    # A provision is never a Sum Insured. A figure-less row whose description
    # IS a clause / warranty / condition / exclusion name, or that reads as a
    # sentence rather than a schedule label, is that provision's text leaking
    # into the schedule table: it is held as a candidate, never printed.
    _prov_names: set = set()
    for _plk in ("clauses", "warranties", "conditions", "exclusions"):
        for _pr in ps.get(_plk) or []:
            if isinstance(_pr, dict):
                _n = _norm_name(_named_item(_pr))
                if _n:
                    _prov_names.add(_n)

    _judged_flags: List[bool] = []
    for r in ps.get("sum_insured_rows") or []:
        desc = str(r.get("description") or "").strip()
        if not desc:
            continue
        _judged_flags.append(r.get("applies_to_loss") is True)
        try:
            # NOT `r.get("level") or 1` — level 0 is the SECTION HEADING depth
            # and 0 is falsy, so every heading the model returned was silently
            # promoted to level 1 and the schedule's top level disappeared.
            _lv = r.get("level")
            level = int(_lv) if _lv is not None and str(_lv).strip() != "" else 1
        except Exception:
            level = 1
        _amt = str(r.get("amount") or "").strip()
        _monetary = is_si_amount(_amt)
        _rel = _relevant(r, "sum_insured_rows")
        _why = str(r.get("relevance") or "")
        _dec = ""
        if level > 0 and not _monetary and _SI_WORDING_RE.match(_amt):
            # A basis of valuation, not a figure and not a declared blank/zero.
            _judged_flags.pop()
            si_cands.append(_si_candidate(
                _si_row(desc, _amt, r.get("sl_no", ""), level,
                        r.get("section", ""), "wording",
                        r.get("source_file", ""), r.get("source_label", ""),
                        False, _why),
                "the schedule states a basis of valuation, not a sum insured"))
            continue
        if (level > 0 and not _monetary
                and (_norm_name(desc) in _prov_names or len(desc) > 180)):
            _judged_flags.pop()
            si_cands.append(_si_candidate(
                _si_row(desc, _amt, r.get("sl_no", ""), level,
                        r.get("section", ""), "provision_text",
                        r.get("source_file", ""), r.get("source_label", ""),
                        False, _why),
                "policy provision wording, not a sum insured value"))
            continue
        if _monetary:
            # THE common Sum Insured decision (si_decision): the section that
            # responds to this loss first, then the row. An undecided value in
            # an engaged section is preserved on the section's evidence; an
            # explicit false, or a sibling the pass tied to the loss instead,
            # holds it back as a candidate. A SECTION row (level 0) that
            # carries its own declared figure is that section's Sum Insured
            # and is decided the same way (see si_section_value).
            _dec, _why = si_decision(r, _si_ctx)
            _rel = _dec == APPLICABLE
        if r.get("value_type") and str(r.get("value_kind") or "") in LIMIT_KINDS:
            desc = "%s (%s)" % (desc, r["value_type"])   # what the figure IS, as printed
        rows.append(_si_row(
            desc, r.get("amount", ""), r.get("sl_no", ""), level,
            r.get("section", ""), r.get("value_kind") or "main_si",
            r.get("source_file", ""), r.get("source_label", ""),
            _rel, _why,
        ))
        if r.get("source_pages"):
            rows[-1]["source_pages"] = str(r["source_pages"])
        if _dec:
            rows[-1]["applicability"] = _dec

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
                      _relevant(c, "addon_covers"), str(c.get("relevance") or ""))
        if _relevant(c, "addon_covers"):
            _addon_si.append(row)
        else:
            si_cands.append(_si_candidate(
                row, "add-on cover limit not judged relevant to this loss"))
    if _addon_si:
        rows.append(_si_row(_ADDON_SI_SECTION, "", "", 0, _ADDON_SI_SECTION,
                            "section", "", "", True, ""))
        rows.extend(_addon_si)
        _judged_flags.extend([True] * (len(_addon_si) + 1))   # only relevant ones get here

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
        if _i < len(_judged_flags) and _judged_flags[_i]:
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
    _sec_held = 0
    for i, r in enumerate(_kept):
        # A heading is structure: keep it when a real row still belongs under
        # it. Testing only the NEXT row collapsed Section -> subsection -> item,
        # because a section followed by a subsection looked childless.
        if _is_head(r) and not si_heading_has_children(_kept, i, _is_head):
            if si_section_value(r):
                _out.append(r)             # the section's own applicable SI
            elif is_si_amount(r.get("amount")) and not is_si_total(r):
                _sec_held += 1
                si_cands.append(_si_candidate(r, str(r.get("relevance") or "").strip()
                                              or "section sum insured not applicable to this loss"))
            continue
        _out.append(r)
    if _sec_held:
        notes.append("SI_ROWS_NOT_RELEVANT: %d section sum insured row(s) are not "
                     "printed because they were not judged applicable to this loss "
                     "- each is a candidate" % _sec_held)
    if len(_out) + _sec_held != len(rows):
        notes.append("SI_NON_MONETARY_ROWS: %d extracted row(s) were not "
                     "monetary sum-insured values and were kept out of the "
                     "Sum Insured table" % (len(rows) - len(_out) - _sec_held))
    rows = _out

    # Validator 4 — identical description+amount twice IN ONE SECTION is a
    # duplicate, not two different exposures. Keep the first, drop the repeat.
    # The same label and figure under two sections ("Contents" under Fire and
    # under Burglary) are two covers and both stay.
    seen: set = set()
    deduped: List[Dict[str, Any]] = []
    for r in rows:
        key = (_norm_name(r.get("section")), _norm_name(r["description"]),
               _digits(r["amount"]), r["level"])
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
    _si_unjudged = 0
    _si_held = 0
    for r in deduped:
        if _si_level(r) > 0 and not _relevant(r, "sum_insured_rows"):
            _si_held += 1
            if not _judged(r):
                _si_unjudged += 1
            si_cands.append(_si_candidate(
                r, (str(r.get("relevance") or "").strip()
                    or ("no relevance verdict was returned for this row"
                        if not _judged(r) else "not relevant to this loss"))))
    if _si_held:
        notes.append(
            "SI_ROWS_NOT_RELEVANT: %d Sum Insured row(s) are not printed "
            "because they were not judged relevant to this loss%s - each is "
            "one click away in the Sum Insured dropdown"
            % (_si_held,
               (" (%d of them carried no relevance verdict at all)"
                % _si_unjudged) if _si_unjudged else ""))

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


def _apply_policy_v2(repo: Dict[str, Any], fields: Dict[str, str],
                     prov: Dict[str, Any]) -> None:
    """POLICY_ENGINE=v2: the engine's deterministic projection (policy_engine.adapter)
    replaces the v1 selection for BOTH departments. Its only provider call is the P9
    mapping (one classify-tier judgement, none when a valid persisted mapping matches the
    inputs); derivation and projection are deterministic. A failure is
    recorded (POLICY_ENGINE_V2_FAILED) and fails CLOSED — every extracted row stays a
    candidate, nothing is auto-printed, and no v1 relevance call is made instead."""
    from backend.policy_engine import adapter as _pe
    dept = "Fire" if repo.get("_profile") == "fire" else "Engineering"
    try:
        _pe.apply_v2(repo, fields, prov, department=dept, cap=policy_item_cap(),
                     protected=tuple(_PROTECTED_SOURCES))
    except Exception as e:                         # observable, never a confident value
        log.warning("policy engine v2 failed, policy fields fail closed: %s", e)
        _pe.fail_closed(repo, fields, prov, e, department=dept,
                        protected=tuple(_PROTECTED_SOURCES))


def _apply_policy_structure(repo: Dict[str, Any], fields: Dict[str, str],
                            prov: Dict[str, Any]) -> None:
    """Write the structured policy data into report fields. Mutates in place."""
    # POLICY_ENGINE=v2 (read at call time): the Policy Intelligence Engine is the ONE
    # writer of every report-facing policy field — Fire and Engineering alike. Under v1
    # (the default) nothing below this branch changes and the engine is never imported.
    from backend.policy_engine import engine_version as _pe_version
    if _pe_version() == "v2":
        _apply_policy_v2(repo, fields, prov)
    else:
        _apply_policy_structure_v1(repo, fields, prov)
    # Either engine decided applicability; the documentary values it could not
    # decide stay visible beside that decision (never chosen to fill a blank).
    project_policy_references(repo, fields, prov)
    from backend.rag.fact_audit import record_gate
    record_gate(repo, fields, report_department(repo), "POST_POLICY")   # telemetry: never raises


def _apply_policy_structure_v1(repo: Dict[str, Any], fields: Dict[str, str],
                               prov: Dict[str, Any]) -> None:
    import json as _json
    ps = _merge_policy_structures(repo)
    # Before any decision reads the verdicts: a verdict that depends on an insured
    # interest the evidence leaves open is held, and every Sum Insured figure is
    # typed by what the policy's own wording says it is (both on the merged copy).
    _own_notes(fields, prov, "_coverage_notes", INTEREST_NOTE, apply_interest_gate(ps, fields))
    type_si_rows(ps)
    if repo.get("_profile") == "fire":
        # The Fire ILA's own selection: explicit verdicts only, no Engineering
        # lists. It also clears stale Fire values when the structure is gone.
        apply_fire_policy(repo, ps, fields, prov)
        return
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
    # Provenance of every report-facing policy decision (surveyor-only).
    _selection: List[Dict[str, Any]] = [
        dict(policy_selection_entry(r, "sum_insured", r.get("applicability", ""),
                                    r.get("relevance", "")),
             printed=bool(r.get("applies_to_loss")))
        for r in si_rows if r.get("applicability")]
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
        # Print the excess provisions that govern THIS loss, and ONLY those.
        # There is deliberately no "if everything was filtered, print it all"
        # fallback any more: that is fail-open auto-inclusion, and it is what
        # put provisions nothing had judged into the client's report. An excess
        # that is not auto-included is still a candidate, one click away.
        # Same selection order as the five policy lists: dedupe -> claim-aware
        # section gate -> fail-closed verdict -> materiality ranking -> cap.
        _exc_seen: set = set()
        _exc_dupes = 0
        _exc_items: List[Dict[str, Any]] = []
        for _r in exc:
            if not isinstance(_r, dict):
                continue
            _k = (_norm_name(_r.get("claim_type")) + "|"
                  + _norm_name(_r.get("text"))[:160])
            if _k.strip("|") and _k in _exc_seen:
                _exc_dupes += 1
                continue
            _exc_seen.add(_k)
            _exc_items.append(_r)
        if _exc_dupes:
            notes.append("DUPLICATE_POLICY_ITEM: %d repeated excess provision(s) "
                         "collapsed to one entry each" % _exc_dupes)
        _exc_cap = policy_item_cap()
        _exc_terms = _claim_terms(fields)
        _exc_app, _exc_act = applicable_sections(ps)
        _exc_eligible: List[Tuple[int, Dict[str, Any]]] = []
        _exc_held: List[Tuple[Dict[str, Any], str]] = []
        _exc_unjudged = 0
        _exc_sel: Dict[int, Dict[str, Any]] = {}
        for _i, _r in enumerate(_exc_items):
            _role = excess_misclassified(_r)
            _dec, _reason = ((NOT_APPLICABLE, "classified as %s wording, not an "
                              "excess / deductible" % _role) if _role
                             else policy_decision(_r, _exc_app, _exc_act))
            _exc_sel[_i] = policy_selection_entry(_r, "excess", _dec, _reason)
            if _dec == APPLICABLE:
                _exc_eligible.append((_i, _r))
                continue
            if not _judged(_r):
                _exc_unjudged += 1
            _exc_held.append((_r, _reason))
        _exc_print, _exc_capped = _rank_and_cap(
            [(i, dict(r, name=str(r.get("text") or "")))
             for i, r in _exc_eligible], _exc_terms, _exc_cap)
        for _r, _reason in _exc_held + [
                (r, "relevant to this loss, but beyond the %d-item report "
                    "limit — one click away" % _exc_cap)
                for _i, r in _exc_capped]:
            _t = re.sub(r"\s+", " ", str(_r.get("text") or "")).strip()
            _ct = re.sub(r"\s+", " ", str(_r.get("claim_type") or "")).strip()
            if _t:
                _cand_rows.append({
                    "list": "excess",
                    "name": (f"{_ct} — {_t}" if _ct else _t),
                    "code": "", "wording": _t, "suggested_name": "",
                    "match_status": "not_relevant", "match_score": 0.0,
                    "reason": _reason,
                    "source_file": str(_r.get("source_file") or ""),
                })
        if _exc_held:
            notes.append(
                "POLICY_ITEMS_NOT_RELEVANT: %d of %d excess provision(s) were "
                "not judged relevant to this loss and are candidates, not "
                "report content%s"
                % (len(_exc_held), len(_exc_items),
                   (" (%d of them carried no relevance verdict at all)"
                    % _exc_unjudged) if _exc_unjudged else ""))
        if _exc_capped:
            notes.append(
                "POLICY_ITEMS_CAPPED: %d relevant excess provision(s) beyond "
                "the %d-item report limit are candidates, not report content"
                % (len(_exc_capped), _exc_cap))
        exc = [r for i, r in enumerate(_exc_items) if i in _exc_print]
        notes.extend(excess_conflicts(exc))
        for _i, _e in sorted(_exc_sel.items()):
            _e["printed"] = _i in _exc_print
            _selection.append(_e)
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
    # ── The five policy lists: report-facing selection, decided ONCE ───────
    #    dedupe -> claim-aware section gate -> fail-closed item relevance ->
    #    materiality ranking -> cap. NAMES only; the monetary limits already
    #    went to the SI table above and the underlying objects keep both.
    _unplaced_limits: List[str] = []
    _extracted_lists: set = set()
    _cap = policy_item_cap()
    _terms = _claim_terms(fields)
    _app, _act = applicable_sections(ps)
    for fkey, pkey, _section in _POLICY_LIST_MAP:
        items = ps.get(pkey) or []
        if not items or _is_protected(prov, fkey):
            continue
        _extracted_lists.add(fkey)
        # Boilerplate a package policy reprints under every section is ONE
        # provision. Collapsed before anything is ranked or capped, so the cap
        # is never spent twice on the same wording. `ps` keeps every row.
        items, _dupes = _dedupe_items(items)
        if _dupes:
            notes.append("DUPLICATE_POLICY_ITEM: %d repeated %s collapsed to "
                         "one entry each" % (_dupes, _section.lower()))

        def _text_of(r: Dict[str, Any], _pkey: str = pkey) -> str:
            """The printed form of one item. P0-D: the ADD-ON COVERS section
            carries cover NAMES only — a monetary add-on limit is an exposure
            and goes to the Sum Insured table, and a limit that cannot be a sum
            insured (a time limit, a percentage, a formula) is reported to the
            surveyor rather than glued onto the cover's name."""
            n = _named_item(r)
            lim = re.sub(r"\s+", " ", str(r.get("limit") or "")).strip()
            if _pkey == "addon_covers":
                if lim and not is_si_amount(lim):
                    _unplaced_limits.append(f"{n}: {lim}")
                return _cover_name_only(n)
            return f"{n} — Limit: {lim}" if lim else n

        def _cand(r: Dict[str, Any], reason: str,
                  _pkey: str = pkey) -> Dict[str, Any]:
            text = _text_of(r, _pkey)
            return {
                "list": _pkey,
                "name": text,
                "code": str(r.get("code") or ""),
                "wording": text,
                "suggested_name": str(r.get("suggested_name") or ""),
                "match_status": str(r.get("match_status") or "unmatched"),
                "match_score": r.get("match_score", 0.0),
                "reason": reason,
                "source_file": str(r.get("source_file") or ""),
            }

        # Eligibility, in this order: the claim-aware SECTION gate, the
        # fail-closed item verdict (§5.5 — true prints, false and unjudged do
        # not), and for clauses the master-catalogue confirmation.
        _eligible: List[Tuple[int, Dict[str, Any]]] = []
        _held_rows: List[Tuple[Dict[str, Any], str]] = []
        _held = 0
        _unjudged = 0
        _sel_local: Dict[int, Dict[str, Any]] = {}
        for _i, r in enumerate(items):
            if not _named_item(r):
                continue
            if str(r.get("kind") or "").lower() == "heading":
                continue
            _confirmed = (pkey != "clauses"
                          or str(r.get("match_status") or "") in ("exact", "strong"))
            _dec, _reason = policy_decision(r, _app, _act)
            if _dec == APPLICABLE and not _confirmed:
                _dec, _reason = UNCERTAIN, "not confirmed by the master catalogue"
            _sel_local[_i] = policy_selection_entry(r, pkey, _dec, _reason)
            if _dec == APPLICABLE:
                _eligible.append((_i, r))
                continue
            if _reason != "not confirmed by the master catalogue":
                _held += 1
                if not _judged(r):
                    _unjudged += 1
            _held_rows.append((r, _reason))

        # More genuinely relevant provisions than a client's report can carry:
        # rank by claim materiality and take the top `_cap`. A CEILING, never a
        # target — two eligible provisions print two, none print none.
        _print_idx, _capped = _rank_and_cap(_eligible, _terms, _cap)
        for _i, _e in sorted(_sel_local.items()):
            _e["printed"] = _i in _print_idx
            _selection.append(_e)
        for r, _reason in _held_rows:
            _cand_rows.append(_cand(r, _reason))
        for _ci, r in _capped:
            _cand_rows.append(_cand(
                r, "relevant to this loss, but beyond the %d-item report "
                   "limit for this section — one click away" % _cap))

        lines = []
        for _i, r in enumerate(items):
            n = _named_item(r)
            if not n:
                continue
            if str(r.get("kind") or "").lower() == "heading":
                # A heading is structure, not a provision: it prints only when
                # an item that survived selection still sits under it.
                if any(j > _i for j in _print_idx):
                    lines.append(f"<b>{n}</b>")
                continue
            if _i in _print_idx:
                lines.append(f"{BULLET} {_text_of(r)}")
        # Section 3: what was held back is REPORTED, never hidden. The rows are
        # still in the policy structure and in the Policy Particulars dropdown.
        if _held:
            notes.append(
                "POLICY_ITEMS_NOT_RELEVANT: %d of %d %s were not judged "
                "relevant to this loss and are candidates, not report content%s"
                % (_held, len(items), _section.lower(),
                   (" (%d of them carried no relevance verdict at all)"
                    % _unjudged) if _unjudged else ""))
        if _capped:
            notes.append(
                "POLICY_ITEMS_CAPPED: %d relevant %s beyond the %d-item report "
                "limit are candidates, not report content"
                % (len(_capped), _section.lower(), _cap))
        if not lines and items and not _blank(fields.get(fkey)):
            # Every extracted item was held back and a PREVIOUS run's value is
            # still sitting in the field. Leaving it there is exactly the stale
            # derived value section 8 forbids: the current verdicts say none of
            # these provisions belongs in this report.
            fields.pop(fkey, None)
            prov.pop(fkey, None)
        if lines:
            fields[fkey] = "\n".join(lines)
            prov[fkey] = {"source": src}

    # Which list fields the policy actually printed items for (whatever the
    # relevance verdicts then did with them) — the "As per Policy" fallback
    # must not overwrite a deliberately empty one.
    if _extracted_lists:
        fields["_policy_lists_extracted"] = ",".join(sorted(_extracted_lists))

    if _selection:
        fields["_policy_selection"] = _json.dumps(_selection, ensure_ascii=False)
        prov["_policy_selection"] = {"source": src}
    else:
        fields.pop("_policy_selection", None)
        prov.pop("_policy_selection", None)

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
        notes.append("ADDON_LIMIT_NOT_TABULATED: " + _note_list(_unplaced_limits)
                     + " — not a monetary sum insured, so it is not in the Sum "
                       "Insured table and the Add-on Covers section lists "
                       "names only")
    notes = notes + _dupe_notes + _endorse_notes + _validate_policy(ps, si_rows)
    if notes:
        prev = str(fields.get("_policy_discrepancies") or "").strip()
        merged = "; ".join([p for p in (prev,) if p] + notes)
        fields["_policy_discrepancies"] = merged
        prov["_policy_discrepancies"] = {"source": src}
        # Diagnostics are surveyor panel content, not log volume: a package
        # policy can produce hundreds of them on every prefetch.
        log.info("policy discrepancies (%d chars): %s",
                 len(merged), merged[:500])


# ═════════════════════════════════════════════════════════════════════════════
# FIRE ILA PROFILE — exact Fire evidence and the report-facing policy selection
#
# A Fire case's policy is read ONCE (doc_repo._FIRE_POLICY_QUESTION); this is
# where that read and the claim documents' exact values become report fields.
# NO AI here. Sum Insured and excess are decided by the COMMON applicability
# engine (si_decision / policy_decision) -- the same rules as Engineering; only
# the Fire relevance prompt is stricter (an unconnected row is false). One rule
# differs from Engineering, deliberately:
#
#   * Policy facts come from POLICY / ENDORSEMENT documents only. repo_get
#     falls back to any document when the preferred type is absent, which would
#     let a claim letter's address stand in for the risk location "printed in
#     the policy schedule".
# ═════════════════════════════════════════════════════════════════════════════
_POLICY_DOCS = ("POLICY", "ENDORSEMENT")
# Where a time of loss is read from, most direct account first.
_FIRE_TIME_ORDER = ["JIR", "STATEMENT", "POLICE", "GENERAL", "INTIMATION", "INVOICE"]
# The intimation states the time the loss was REPORTED as; a statement, the time it was noticed.
_FIRE_INTIMATED_ORDER = ["INTIMATION", "GENERAL", "POLICY", "POLICE", "JIR", "MOM", "STATEMENT"]
_FIRE_TIME_IN_TEXT = re.compile(
    r"(?:(?:approx\.?|approximately|about|around|at)\s*)?(?<![\d:.])\b\d{1,2}(?:[:.]\d{2}){0,2}\s*"
    r"(?:a\.?\s?m\b\.?|p\.?\s?m\b\.?|hrs\b\.?|hours\b)", re.I)
_FIRE_STOCK_KEYS = (("stock_total_value", "fire_stock_total"),
                    ("stock_damaged_value", "fire_stock_damaged"),
                    ("stock_safe_value", "fire_stock_safe"))


def _fire_cands(repo: Dict[str, Any], key: str, policy_docs: bool) -> List[Dict[str, Any]]:
    """Source-tagged values of `key` from policy documents only, or from claim
    documents only. An endorsement amends its schedule, so it leads (P9-2)."""
    out = [c for c in repo_get_all(repo, key)
           if c.get("value") not in (None, "", [], {})
           and ((str(c.get("doc_type") or "") in _POLICY_DOCS) == policy_docs)]
    if policy_docs:
        out.sort(key=lambda c: 0 if c.get("doc_type") == "ENDORSEMENT" else 1)
    return out


def _fire_prov(c: Dict[str, Any]) -> Dict[str, Any]:
    p = {"source": f"repo:{c.get('source') or ''}"}
    if c.get("pages"):
        p["pages"] = str(c["pages"])
    return p


def _amount_value(v: Any) -> Optional[int]:
    """Whole rupees of the first figure in `v`, or None. Presentation-free."""
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v or ""))
    if not m:
        return None
    try:
        n = float(m.group(0).replace(",", ""))
    except ValueError:
        return None
    # a figure stated in lakh / crore ('12 lakh', 'Rs. 1.2 crore') is that many rupees, never 12
    sc = re.match(r"\s*(lakhs?|lacs?|crores?|cr)\b", str(v or "")[m.end():], re.I)
    if sc:
        n *= 10000000 if sc.group(1).lower().startswith("c") else 100000
    return int(round(n))


def fire_si_counted(rows: List[Dict[str, Any]]) -> List[bool]:
    """Which printed Fire Sum Insured rows ADD to the total. A row nested under
    an earlier printed row of the SAME section (a deeper level) is part of that
    row -- a sub-limit or a component -- and is not counted twice."""
    flags, stack, prev_sec = [], [], None
    from backend.rag.policy_particulars import _REFERENCE_ROW_RE
    ref_secs = {_norm_name(r.get("section")) for r in rows or []
                if isinstance(r, dict) and _REFERENCE_ROW_RE.match(str(r.get("description") or ""))
                and _amount_value(r.get("amount")) is not None}
    for r in rows or []:
        sec = _norm_name(r.get("section"))
        if ref_secs and sec not in ref_secs:
            # an annexure's own row beside the schedule row that refers to it: a
            # component / allocation of that policy-level figure, never added to it
            flags.append(False)
            continue
        # A new section label starts a new scope -- unless the row still sits
        # under a printed parent: a SECTION row (level 0) scopes every deeper
        # row after it, and a row whose section label NAMES a printed row
        # ("3. Money Insurance" under the breakup line "Money Insurance") is
        # that row's child. Either way its figure is not counted twice.
        _head = re.sub(r"^\d+[a-z]?\s+", "", sec)   # '10a public liability' -> 'public liability'
        if sec != prev_sec and not (stack and (stack[0][0] <= 0 or any(
                d and _head.startswith(d) for _, d in stack))):
            stack = []
        prev_sec = sec
        lv = _si_level(r)
        while stack and stack[-1][0] >= lv:
            stack.pop()
        if stack or _amount_value(r.get("amount")) is None \
                or str(r.get("value_kind") or "") in LIMIT_KINDS or is_si_total(r):
            # a LIMIT of indemnity or a declared value is never part of a total, and
            # a printed TOTAL line is the arithmetic of the rows, never one of them
            flags.append(False)
            continue
        flags.append(True)
        stack.append((lv, _norm_name(r.get("description"))))
    return flags


def fire_si_total(rows: List[Dict[str, Any]]) -> Optional[int]:
    """Deterministic TOTAL of the printed Fire Sum Insured rows (see
    fire_si_counted). None when no row carries a figure. Never includes a claim,
    provision or premium figure: the rows are schedule values only."""
    flags = fire_si_counted(rows)
    if not any(flags):
        return None
    return sum(_amount_value(r.get("amount")) or 0
               for r, f in zip(rows or [], flags) if f)


def _schedule_docs(repo: Dict[str, Any]) -> set:
    """POLICY / ENDORSEMENT documents that were read AS the policy schedule.
    A claim form or annexure the classifier called POLICY fails the schedule
    gate (ps_skipped says why) and is a claim document for every policy FACT:
    its machine-location box is not the risk location "printed in the policy"."""
    return {fn for fn, d in (repo.get("documents") or {}).items()
            if str(d.get("doc_type") or "") in _POLICY_DOCS and not d.get("ps_skipped")
            # POLICY_ENGINE=v2: S0 routed the document, and one it did not read as a
            # contract (a claim form, a mail chain quoting the policy) is claim evidence
            and not (isinstance(d.get("policy_route"), dict)
                     and not d["policy_route"].get("read"))}


_SCHEDULE_FACTS = ("insured", "insurer", "policy_period", "risk_location", "occupancy",
                   "fire_occupancy", "type_of_policy")


def fire_repo(repo: Dict[str, Any]) -> bool:
    """A repo built under the Fire ILA profile (doc_repo.build_repo profile='fire')."""
    return str((repo or {}).get("_profile") or "") == "fire"


def content_key(repo: Dict[str, Any], fn: str) -> str:
    """The order of two EQUALLY ranked documents that no file name and no upload order
    decides (Fire ILA): the document's own content hash (src_hash); its name breaks a tie
    only between two identical copies, which state the same facts."""
    return "%s|%s" % (str((((repo or {}).get("documents") or {}).get(fn) or {}).get("src_hash") or ""), fn)


def schedule_order(repo: Dict[str, Any], docs) -> List[str]:
    """Schedule documents, the one carrying most of a schedule's OWN facts first
    (insured, insurer, period, risk location, occupancy, policy type). A claim
    summary that quotes a policy number and period is read after the printed
    policy, never instead of it; ties keep a stable order -- the content's under the
    Fire profile (content_key), the name's for every other family (unchanged)."""
    d = repo.get("documents") or {}
    tie = (lambda fn: content_key(repo, fn)) if fire_repo(repo) else (lambda fn: fn)
    return sorted(docs, key=lambda fn: (-sum(
        1 for k in _SCHEDULE_FACTS
        if str(((d.get(fn) or {}).get("fields") or {}).get(k) or "").strip()), tie(fn)))


def _fire_loc_rank(v: str) -> int:
    """An address (a plot / PIN / street number) before a bare room name."""
    return 0 if re.search(r"\d", v or "") else 1


# Most direct account of WHERE the loss happened first.
_FIRE_LOSS_LOC_ORDER = ["JIR", "STATEMENT", "POLICE", "GENERAL", "INTIMATION", "MOM"]


def case_record(fields: Dict[str, Any], prov: Dict[str, Any]) -> Dict[str, Any]:
    """The case record's (website API) own values -- the only field values that are an
    independent source beside the documents."""
    return {k: v for k, v in (fields or {}).items()
            if str(((prov or {}).get(k) or {}).get("source") or "") in ("website_api", "api")}


def _fire_locations(repo: Dict[str, Any], fields: Dict[str, str],
                    schedule: set, case_record: Optional[Dict[str, Any]] = None
                    ) -> Tuple[str, str, str, str, Optional[str]]:
    """(loss_location, survey_location, repair_location, note, loss_source).

    Three places, never substituted for one another: where the loss OCCURRED,
    where the property was SURVEYED, and where it was SENT FOR REPAIR. A
    recorded loss address that is really the survey site or the repairer --
    while a claim document records a different place of loss -- is never
    printed as the place of loss. loss_location is "" when the recorded value
    stands; survey / repair are "" when they are the place of loss."""
    from backend.rag.loc_match import location_match, _tokens

    def _cands(key):
        return [c for c in repo_get_all(repo, key)
                if str(c.get("value") or "").strip() and c.get("source") not in schedule]

    sp = lambda v: re.sub(r"\s+", " ", str(v or "")).strip()
    same = lambda a, b: bool(a and b and location_match(a, b)[0])
    by_addr = lambda c: (_fire_loc_rank(str(c["value"])), -len(str(c["value"])))
    rep_c = sorted(_cands("repair_location"), key=by_addr)
    repair = sp(rep_c[0]["value"]) if rep_c else ""
    # A document that gives the repairer's address as the "location of loss"
    # ranks below one that does not -- never dropped: a repair made on site IS
    # at the place of loss.
    loss_c = sorted(_cands("location_of_loss"), key=lambda c: (
        same(sp(c["value"]), repair), _fire_loc_rank(str(c["value"])),
        _FIRE_LOSS_LOC_ORDER.index(c.get("doc_type"))
        if c.get("doc_type") in _FIRE_LOSS_LOC_ORDER else 99))
    from backend.rag.evidence_reconcile import document_reliability as _drel
    _rel0 = _drel(repo, case_record)
    _ok = lambda c: bool((_rel0.get(str(c.get("source") or "")) or {}).get("reliable", True))
    variants: List[Dict[str, str]] = []
    for i, c in enumerate(loss_c):
        if _ok(c):
            continue
        for o in loss_c:
            if o is not c and _ok(o) and _place_variant(str(c["value"]), str(o["value"])):
                variants.append({"from": sp(c["value"]), "to": sp(o["value"]),
                                 "source": str(c.get("source") or ""), "by": str(o.get("source") or "")})
                loss_c[i] = dict(c, value=o["value"])
                break
    # CANONICAL ENTITY (FIRE-1 real-document correction): an OCR transcription that misreads the
    # insured's / insurer's name inside a place reading ('Madhvi Traders, Plot 4 ...' for the
    # canonical 'Madhavi Traders') prints the canonical name; the reading as transcribed stays in
    # provenance and is named to the surveyor -- never printed as the premises name.
    from backend.rag.entity_reconcile import canonicalize_text as _canon
    _ent_notes: List[str] = []

    def _canon_cand(c):
        recs = (_rel0.get(str(c.get("source") or "")) or {}).get("entity_misreadings") or []
        v = str(c.get("value") or "")
        nv = v
        for e in recs:
            nv, ch = _canon(nv, [(e["misread"], e["canonical"])], e.get("context") or [])
            if ch:
                _ent_notes.append("ENTITY_VARIANT_RECONCILED: %s reads the %s name as '%s' where the case record "
                                  "and the other sources read '%s' - the canonical name is used, verify against "
                                  "the source" % (c.get("source"), e.get("entity"), str(e.get("read_as") or "").replace(";", ","),
                                                  str(e.get("canonical_value") or "").replace(";", ",")))
        return dict(c, value=nv, read_as=v) if nv != v else c
    loss_c = [_canon_cand(c) for c in loss_c]
    # OUR survey site never comes from ANOTHER party's record: a place another party's report
    # says ITS inspection was held at (an earlier firm's report, an OEM / repairer visit, a
    # policy-typed annexure) is that party's event (survey_record_role, by role and CONTENT;
    # a survey note the classifier left GENERAL is still read)
    from backend.rag.narrative_guard import passages_from_bundle as _pfb
    _dtext: Dict[str, str] = {}
    for _d, _p, _t in _pfb(str(repo.get("_cache_bundle") or "")):
        _dtext[_d] = (_dtext.get(_d, "") + "\n" + str(_t or ""))[:20000]
    _dt = lambda c: str(c.get("doc_type") or (repo.get("doc_types") or {}).get(c.get("source")) or "").upper()
    _not_ours = lambda c: survey_record_role(_dt(c), _dtext.get(str(c.get("source") or ""), "")) == "other"
    surv_c = sorted([_canon_cand(c) for c in _cands("place_held_at") if not _not_ours(c)], key=by_addr)
    # every site a meeting record lists the survey at (a survey held at two sites names both)
    for c in repo_get_all(repo, "survey_locations"):
        if c.get("source") in schedule or not isinstance(c.get("value"), list) or _not_ours(c):
            continue
        for v in c["value"]:
            if str(v or "").strip() and not any(sp(v) == sp(x.get("value")) for x in surv_c):
                surv_c.append(dict(c, value=str(v)))
    # a survey site read from an UNRELIABLE transcription (handwriting OCR nothing else
    # corroborates: 'Colony Qzorb') never prints -- it is named for verification
    # (corroboration comes from the OTHER documents and the case record only: a field this
    # pipeline derived from the same document earlier would corroborate it with itself)
    from backend.rag.evidence_reconcile import document_reliability, reliable_reading
    _rel = document_reliability(repo, case_record)
    held_notes: List[str] = []
    _kept = []
    for c in surv_c:
        ok, miss = reliable_reading(repo, case_record, str(c.get("source") or ""), c.get("value"), _rel)
        if ok:
            _kept.append(c)
        else:
            held_notes.append("FIRE_OCR_UNCORROBORATED: %s reads the survey location as '%s' - '%s' is "
                              "stated by no other source and the document's handwriting transcription is "
                              "unreliable - not printed, verify against the source"
                              % (c.get("source"), sp(c.get("value")).replace(";", ","), "', '".join(miss)))
    surv_c = _kept
    recorded = sp(fields.get("location_of_loss"))
    doc_loss = sp(loss_c[0]["value"]) if loss_c else ""
    survey = sp(surv_c[0]["value"]) if surv_c else ""
    # (doc_loss vs survey is deliberately not compared: two addresses in one
    # town share a PIN, and location_match treats a shared PIN as identity.)
    note, src, place = "", None, recorded or doc_loss
    if recorded and doc_loss and not same(recorded, doc_loss) and is_sublocation(doc_loss):
        # an area inside the premises the case record names: the same place, stated finer
        src = str(loss_c[0].get("source") or "")
        place = "%s, %s" % (doc_loss.rstrip(" ,"), recorded)
    elif recorded and doc_loss and not same(recorded, doc_loss):
        why = ("where the survey was held" if same(recorded, survey) else
               "where the property was sent for repair" if same(recorded, repair) else "")
        if why:
            src = str(loss_c[0].get("source") or "")
            place = doc_loss
            # one '; '-free line: notes are joined / split on ';'
            note = ("FIRE_LOSS_LOCATION: the recorded loss address '%s' is %s - the "
                    "place of loss is taken from %s ('%s')" % (recorded, why, src, doc_loss))
    # location_match calls a short address "the same" as any longer one that
    # contains it; an address naming three places the place of loss does not
    # (a repairer's name, street, town) is somewhere else. A LANDMARK ('near the
    # godown', 'opposite the bus stand') names no other place, and an OCR variant
    # of a word the place of loss carries (one letter misread) is that word: neither
    # makes the survey site another place.
    # the place of loss AND the claim documents' own reading of it -- a survey at the
    # documented incident site is never 'not the place of loss' because the case record
    # states the place more coarsely. (A recorded address shown above to be the survey
    # site or the repairer's is never a reading; a document reading that IS the repairer's
    # address never makes the repair 'the place of loss'.)
    def elsewhere(x: str, also: Tuple[str, ...] = ()) -> str:
        if not (x and place):
            return ""
        readings = [p for p in dict.fromkeys((place,) + tuple(a for a in also if a)) if p]
        for pl in readings:
            if not same(x, pl):
                continue
            mine = set(_tokens(pl))
            extra = {t for t in set(_tokens(_LANDMARK_RE.sub(" ", x))) - mine
                     if not any(_word_variant(t, p) for p in mine)}
            if len(extra) < 3:
                return ""
        mine = {t for pl in readings for t in _tokens(pl)}
        extra = {t for t in set(_tokens(_LANDMARK_RE.sub(" ", x))) - mine
                 if not any(_word_variant(t, p) for p in mine)}
        return x if extra else ""
    held_notes += ["FIRE_LOCATION_VARIANT: %s reads the place of loss as '%s' - an unreliable transcription "
                   "of the reading '%s' (%s), which is used - verify against the source"
                   % (v["source"], v["from"].replace(";", ","), v["to"].replace(";", ","), v["by"])
                   for v in variants]
    note = "; ".join([n for n in [note] + held_notes + list(dict.fromkeys(_ent_notes)) if n])
    _doc = (doc_loss,) if doc_loss and not same(doc_loss, repair) else ()
    # every recorded survey site that is not the place of loss (a store the damaged property
    # was taken to, a second site): each named, never only the first
    sites: List[str] = []
    for c in surv_c:
        e = elsewhere(sp(c.get("value")), _doc)
        if e and not any(same(e, x) for x in sites):
            sites.append(e)
    return (place if src else ""), " and ".join(sites), elsewhere(repair, ()), note, src


_SUBLOC_WORDS = frozenset((
    "area areas utility utilities plant shed room section department dept unit floor godown store stores "
    "yard bay hall workshop panel dg etp stp wtp boiler house compressor basement ground first second "
    "third terrace roof premises factory site production line building block office warehouse the of in "
    "at insured insureds s inside within main rear front side process processing packing packaging "
    "storage pump substation transformer yard canteen lab laboratory").split())


# Document roles that never record OUR survey: a contract, an intimation, a bill, a police
# record or a witness statement can print a date or a place, never our attendance.
NOT_OUR_SURVEY_TYPES = frozenset(("POLICY", "ENDORSEMENT", "INTIMATION", "INVOICE", "POLICE", "STATEMENT"))
OUR_SURVEY_TYPES = frozenset(("JIR", "MOM", "SURVEY"))
# Another party's inspection, by CONTENT: an OEM / repairer service record, or another
# surveyor's loss advice / survey report (ours carries the AKG name).
_SERVICE_REPORT_RE = re.compile(r"\b(?:service\s+(?:report|engineer|call)|job\s+card|breakdown\s+call|"
                                r"field\s+service|warranty\s+(?:inspection|claim)|repair\s+report)\b", re.I)
_LOSS_ADVICE_RE = re.compile(r"\b(?:(?:interim|immediate|preliminary)\s+loss\s+advice|"
                             r"(?:preliminary|final)\s+survey\s+report)\b", re.I)
_AKG_RE = re.compile(r"\bAKG\b", re.I)


def survey_record_role(doc_type: str = "", text: str = "", roles=()) -> str:
    """'ours' / 'other' / 'unknown': whether a document can be OUR survey record.

    OUR record: a JIR / minutes / survey record (classified type), or a document whose own
    text records what was physically verified during our visit (narrative_guard, by content).
    ANOTHER party's: a role that never records our survey, or content that is an OEM /
    repairer service record or another surveyor's loss advice. `roles`: the fact's own
    content roles (source_roles) where no type is known -- a source carrying the CONTRACT's
    content and no meeting record (an earlier firm's report quoting the policy) is not ours.
    A file name decides nothing and an untyped document with no signal is 'unknown' -- its
    recorded survey site is still read (it never establishes attendance on its own, a bare
    date being no visit)."""
    t = str(doc_type or "").upper()
    rs = {str(r).upper() for r in roles or ()}
    if t in OUR_SURVEY_TYPES or (not t and "MEETING_RECORD" in rs):
        return "ours"
    if not t and "POLICY_CONTRACT" in rs:
        return "other"
    if text:
        from backend.rag.narrative_guard import _records_our_verification
        if t not in NOT_OUR_SURVEY_TYPES and _records_our_verification(text):
            return "ours"
    if t in NOT_OUR_SURVEY_TYPES:
        return "other"
    if text and (_SERVICE_REPORT_RE.search(text) or (_LOSS_ADVICE_RE.search(text) and not _AKG_RE.search(text))):
        return "other"
    return "unknown"


def is_sublocation(v: str) -> bool:
    """A place reading that is an AREA INSIDE premises (utilities area, plant room, shed,
    'near ETP' ...) and carries no address of its own: no number, no place name."""
    v = str(v or "")
    if not v.strip() or re.search(r"\d", v):
        return False
    toks = re.findall(r"[a-z]+", _LANDMARK_RE.sub(" ", v).lower())
    return bool(toks) and len(toks) <= 6 and all(t in _SUBLOC_WORDS for t in toks)


def _place_variant(a: str, b: str) -> bool:
    """Two readings of one place differing ONLY in one alphabetic word misread by one
    letter ('Near FTP' / 'Near ETP'); numbers never vary."""
    ta, tb = re.findall(r"[a-z0-9]+", a.lower()), re.findall(r"[a-z0-9]+", b.lower())
    if len(ta) != len(tb) or len(ta) < 2:
        return False
    diff = [(x, y) for x, y in zip(ta, tb) if x != y]
    return (len(diff) == 1 and diff[0][0].isalpha() and diff[0][1].isalpha()
            and len(diff[0][0]) == len(diff[0][1])
            and sum(p != q for p, q in zip(*diff[0])) == 1)


def location_variants(note_text: str) -> List[Tuple[str, str]]:
    """(misread, reading) pairs named by FIRE_LOCATION_VARIANT notes."""
    return [(m.group(1), m.group(2)) for m in re.finditer(
        r"FIRE_LOCATION_VARIANT: \S+ reads the place of loss as '([^']+)' - an unreliable "
        r"transcription of the reading '([^']+)'", str(note_text or ""))]


_LANDMARK_RE = re.compile(r"\b(?:near|opp(?:osite)?\.?|behind|beside|adjacent\s+to|next\s+to|"
                          r"close\s+to|in\s+front\s+of)\s+[^,;\n]*", re.I)


def _word_variant(a: str, b: str) -> bool:
    """Two readings of one word: one letter apart (short codes), or close spelling."""
    if a == b:
        return True
    if len(a) == len(b) and len(a) <= 5:
        return sum(x != y for x, y in zip(a, b)) <= 1
    from difflib import SequenceMatcher
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.84


def _fire_ident_re(ident: str):
    """Boundary-safe pattern for an item identifier ('PX-4' matches 'PX 4',
    '(PX4)'; never 'PX-40'). None unless it carries letters AND digits."""
    parts = re.findall(r"[a-z]+|\d+", str(ident or "").lower())
    if len("".join(parts)) < 3 or not any(p.isdigit() for p in parts) \
            or not any(p.isalpha() for p in parts):
        return None
    return re.compile(r"(?<![a-z0-9])" + r"[\s\-_/.]*".join(parts) + r"(?![a-z0-9])")


def _fire_covered_items(repo: Dict[str, Any], schedule: set) -> List[Dict[str, Any]]:
    """Insured items the POLICY lists individually (schedule / annexure) that
    the claim evidence names by the same identifier -- the common covered AND
    affected property. Nothing is matched on a description alone."""
    import json as _json
    items, lists_from = [], set()
    for c in repo_get_all(repo, "policy_structure"):
        rows = (c.get("value") or {}).get("insured_items") if isinstance(c.get("value"), dict) else None
        for r in rows or []:
            if isinstance(r, dict) and str(c.get("doc_type") or "") in _POLICY_DOCS:
                items.append(dict(r, source_file=str(c.get("source") or "")))
                lists_from.add(c.get("source"))
    for c in repo_get_all(repo, "insured_items"):
        if str(c.get("doc_type") or "") in _POLICY_DOCS and isinstance(c.get("value"), list):
            items += [dict(r, source_file=str(c.get("source") or ""))
                      for r in c["value"] if isinstance(r, dict)]
            lists_from.add(c.get("source"))
    if not items:
        return []
    evidence = {fn: _json.dumps({k: v for k, v in (d.get("fields") or {}).items()
                                 if k not in ("policy_structure", "insured_items")},
                                ensure_ascii=False).lower()
                for fn, d in (repo.get("documents") or {}).items()
                if fn not in schedule and fn not in lists_from}
    out, seen = [], set()
    for r in items:
        rx = _fire_ident_re(r.get("identifier"))
        if not rx:
            continue
        hits = [fn for fn, txt in evidence.items() if rx.search(txt)]
        key = _norm_name(r.get("identifier"))
        if hits and key not in seen:
            seen.add(key)
            out.append({k: re.sub(r"\s+", " ", str(r.get(k) or "")).strip() for k in
                        ("identifier", "description", "make", "year", "amount", "source_file")}
                       | {"matched_in": hits})
    return out


# Measured ratings a document may state for the affected item. A value that
# the documents state differently is a DISCREPANCY: reported with each source,
# never resolved by picking one.
_SPEC_RE = re.compile(r"(?<![\d.,])(\d+(?:\.\d+)?)\s*(rpm|k\.?\s?w\.?\s?p|k\.?\s?v\.?\s?a|"
                      r"m\.?\s?v\.?\s?a|k\.?\s?w|m\.?\s?w|h\.?\s?p)(?![a-z])", re.I)
_SPEC_UNIT = {"rpm": "RPM", "kwp": "kWp", "kva": "kVA", "mva": "MVA", "kw": "kW",
              "mw": "MW", "hp": "HP"}


def _spec_hits(text: str) -> List[Tuple[str, str, int]]:
    out = []
    for m in _SPEC_RE.finditer(str(text or "")):
        u = _SPEC_UNIT.get(re.sub(r"[\s.]", "", m.group(2).lower()))
        if u:
            v = m.group(1).rstrip("0").rstrip(".") if "." in m.group(1) else m.group(1)
            out.append((u, v, m.start()))
    return out


_PAGE_MARK_RE = re.compile(r"\[p(\d+)\]")


def _page_at(text: str, pos: int) -> str:
    """Page of a position in one document's bundle text (its [pN] markers)."""
    last = ""
    for m in _PAGE_MARK_RE.finditer(text, 0, pos):
        last = m.group(1)
    return last


# ── Cross-document reconciliation (COMMON: every profile) ────────────────────
# The same fact stated differently -- a rating, a date, a policy number -- is
# REPORTED with every source, never resolved by picking one. The one exception
# is a reading the documents themselves disprove: when ONE document states the
# same item's rating twice and only one reading sits on a page read from the
# document's own DIGITAL text (repo["_page_kinds"], the OCR engine's scan
# decision), that is the document's value and the other is an OCR misread,
# kept for the surveyor. OCR never outranks OCR: two OCR readings stay disputed.
def spec_conflicts(repo: Dict[str, Any], skip: set = frozenset()) -> Dict[str, Any]:
    """{"conflicts": [...], "superseded": [...]} for the affected item's ratings.

    Read from each document's item evidence (affected item, item list, line
    items). A document whose own text reads the same rating differently next
    to the same item (an OCR reading on another page) contributes that reading
    too. A document that states two values in its own item list describes two
    items, and that unit is not compared."""
    docs = repo.get("documents") or {}
    kinds = repo.get("_page_kinds") or {}
    bundle = str(repo.get("_cache_bundle") or "")
    texts = {m.group(1): m.group(2) for m in re.finditer(
        r"===== DOCUMENT: (.+?) \(TYPE: [^)]*\) =====\n(.*?)(?=\n===== DOCUMENT: |\Z)", bundle, re.S)}
    readings: Dict[str, Dict[str, List[str]]] = {}
    multi: set = set()
    superseded: List[Dict[str, str]] = []
    for fn, d in docs.items():
        if fn in skip:
            continue
        f = d.get("fields") or {}
        ev = [str(f.get("affected_item_name") or "")]
        for key, sub in (("item_quantities", ("item", "specification")),
                         ("line_items", ("description",))):
            for r in f.get(key) or []:
                if isinstance(r, dict):
                    ev.append(" ".join(str(r.get(s) or "") for s in sub))
        own: Dict[str, set] = {}
        for e in ev:
            for u, v, _ in _spec_hits(e):
                own.setdefault(u, set()).add(v)
        multi |= {u for u, vs in own.items() if len(vs) > 1}
        if not own:
            continue
        txt = re.sub(r"<[^>]+>", " ", texts.get(fn, ""))
        hits = _spec_hits(txt)
        for u, v, pos in hits:
            if u in own and v not in own[u] and any(
                    u2 != u and v2 in own.get(u2, ()) and abs(p2 - pos) < 60
                    for u2, v2, p2 in hits):
                own[u].add(v)            # same item, read differently in this document
        for u, vs in own.items():
            digital = {v for v in vs if any(
                u2 == u and v2 == v and (kinds.get(fn) or {}).get(_page_at(txt, pos)) == "digital"
                for u2, v2, pos in hits)}
            if len(vs) > 1 and len(digital) == 1:
                good = next(iter(digital))
                superseded += [{"doc": fn, "unit": u, "value": v, "verified": good}
                               for v in sorted(vs - digital)]
                own[u] = {good}
        for u, vs in own.items():
            for v in vs:
                readings.setdefault(u, {}).setdefault(v, []).append(fn)
    from backend.rag.evidence_reconcile import doc_label as _doc_label
    # each document named by what its CONTENT is (its classified type), never its file name
    return {"conflicts": [{"unit": u, "readings": [{"value": v, "docs": fs} for v, fs in vals.items()],
                           "labels": {fn: _doc_label(repo, fn) for fs in vals.values() for fn in fs}}
                          for u, vals in readings.items() if len(vals) > 1 and u not in multi],
            "superseded": superseded}


_MONTHS3 = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul",
                                         "aug", "sep", "oct", "nov", "dec"), 1)}


def _date_key(v: Any) -> Optional[Tuple[int, int, int]]:
    """(y, m, d) of the first date in `v`: ISO, dd-mm-yyyy or '21 Sep 2026'."""
    s = str(v or "")
    m = re.search(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.search(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})(?!\d)", s)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            # '21 Sep 2026' and a schedule's own '01-JUL-25'
            m = re.search(r"(?<!\d)(\d{1,2})\s*(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3})[A-Za-z]*\.?,?[\s-]+(\d{4}|\d{2})(?!\d)", s)
            if not m:
                return None
            d, mo, y = int(m.group(1)), _MONTHS3.get(m.group(2).lower(), 0), int(m.group(3))
    y += 2000 if y < 100 else 0
    return (y, mo, d) if 1 <= mo <= 12 and 1 <= d <= 31 else None


# Identity facts every department prints, compared across every document.
_SCALAR_FACTS = (("date_of_loss", "date of loss"), ("policy_no", "policy number"))


def scalar_conflicts(repo: Dict[str, Any], fields: Dict[str, str],
                     prov: Dict[str, Any]) -> List[str]:
    """FACT_CONFLICT notes: a date of loss / policy number that two sources
    (documents, or a document and the website API) state differently. The
    printed value is not changed; the disagreement is reported."""
    notes = []
    for key, label in _SCALAR_FACTS:
        cands = [(c.get("value"), str(c.get("source") or "")) for c in repo_get_all(repo, key)]
        if str((prov.get(key) or {}).get("source") or "") in ("website_api", "api"):
            cands.append((fields.get(key), "website API"))
        groups: Dict[Any, List[str]] = {}
        shown: Dict[Any, str] = {}
        for v, src in cands:
            if key == "date_of_loss":
                if fire_repo(repo):
                    from backend.rag.fire_source_review import date_key
                    k = date_key(v)
                else:
                    k = _date_key(v)
                disp = "%02d-%02d-%04d" % (k[2], k[1], k[0]) if k else ""
            else:
                k = re.sub(r"[\W_]+", "", str(v or "")).upper() or None
                disp = str(v or "").strip()
            if not k:
                continue
            # a policy number printed with a renewal suffix is the same policy
            k = next((g for g in groups if key == "policy_no" and (g in k or k in g)), k)
            groups.setdefault(k, []).append(src)
            shown.setdefault(k, disp)
        if len(groups) > 1:
            notes.append("FACT_CONFLICT: %s stated as %s" % (label, " / ".join(
                "%s (%s)" % (shown[k], ", ".join(dict.fromkeys(s))) for k, s in groups.items())))
    # Fire ILA: the FORMAL claim figure two claim documents state differently -- neither is
    # printed as the claim (LOSS CLAIMED requires confirmation), both are named
    groups = claim_figure_readings(repo)
    if fire_repo(repo) and len(groups) > 1:
        from backend.rag.report_text import fmt_money
        notes.append("FACT_CONFLICT: formal claim amount stated as %s - requires confirmation" % " / ".join(
            "%s (%s)" % (fmt_money(str(v)), ", ".join(dict.fromkeys(s))) for v, s in sorted(groups.items())))
    return notes


def claim_figure_readings(repo: Dict[str, Any]) -> Dict[int, List[str]]:
    """{whole rupees: [document, ...]} of every formal claim figure (claim_bill_amount) the
    claim documents state -- the policy schedule never states a claim."""
    schedule = _schedule_docs(repo)
    out: Dict[int, List[str]] = {}
    for c in repo_get_all(repo, "claim_bill_amount"):
        src = str(c.get("source") or "")
        v = _amount_value(c.get("value")) if re.search(r"\d", str(c.get("value") or "")) else None
        if src and src not in schedule and v:
            out.setdefault(v, []).append(src)
    return out


def _unit_re(unit: str) -> str:
    """'RPM' -> matches RPM / R.P.M / r p m; 'kW' -> KW / K.W / k w."""
    return r"\.?\s?".join(re.escape(ch) for ch in unit.lower())


def apply_verified_readings(fields: Dict[str, str], prov: Dict[str, Any],
                            superseded: List[Dict[str, str]]) -> None:
    """A reading the document's own digital text disproved never prints: in an
    item value taken from THAT document, the OCR misread is replaced by the
    value the same document verifies. Values from any other source (another
    document, the API, the surveyor) are left exactly as they are."""
    for key in ("affected_items_specification", "affected_item_name"):
        src = str((prov.get(key) or {}).get("source") or "")
        v = str(fields.get(key) or "")
        if not (v and src.startswith("repo:")):
            continue
        new = v
        for x in superseded or []:
            if x.get("doc") == src[5:]:
                new = re.sub(r"(?<![\d.,])%s(?=\s*%s(?![a-z]))" % (
                    re.escape(x["value"]), _unit_re(x["unit"])), x["verified"], new, flags=re.I)
        if new != v:
            fields[key] = new
            prov[key] = dict(prov.get(key) or {}, verified_against="digital text of " + src[5:])


def reconcile_facts(repo: Dict[str, Any], fields: Dict[str, str],
                    prov: Dict[str, Any]) -> Dict[str, Any]:
    """The COMMON reconciliation, every profile: rating conflicts, OCR
    misreads the document's own digital text disproves, and identity facts
    stated differently. Written to `_fact_conflicts` (surveyor-only, never
    printed); returns spec_conflicts' result for a profile that prints it."""
    sc = spec_conflicts(repo, _schedule_docs(repo))
    notes = ["SPEC_CONFLICT: %s stated as %s" % (c["unit"], " / ".join(
        "%s (%s)" % (r["value"], ", ".join(r["docs"])) for r in c["readings"]))
        for c in sc["conflicts"]]
    notes += ["OCR_VARIANT_SUPERSEDED: %s reads %s %s on an OCR page and %s %s in its "
              "own digital text - %s %s is used" % (x["doc"], x["value"], x["unit"],
                                                     x["verified"], x["unit"],
                                                     x["verified"], x["unit"])
              for x in sc["superseded"]]
    notes += scalar_conflicts(repo, fields, prov)
    # The same identifier / event date read differently by the claim documents, the
    # case reference a document prints, and documentary amounts read only from a
    # scanned page (evidence_reconcile): reported with every reading, never chosen
    # silently. The structured findings feed the narrative guard and the composers.
    import json as _json
    from backend.rag import evidence_reconcile as ER
    _passages = ER.claim_passages(repo)
    _ids = [r for r in ER.identifier_readings(_passages, repo.get("_page_kinds")) if len(r.get("readings") or []) > 1]
    _events = ER.event_conflicts(ER.event_readings(repo, _passages))
    notes += ER.identifier_notes(_ids) + ER.event_notes(_events) + reference_conflicts(repo, fields, prov)
    if fire_repo(repo):
        from backend.rag.fire_source_review import reconcile
        # These additional OCR/equipment checks belong to Fire ILA Release
        # Review, not the common FSR/LOR conflict gate.
        fields["_fire_source_review_notes"] = _json.dumps(reconcile(repo, fields), ensure_ascii=False)
    notes += ["AMOUNT_UNVERIFIED: %s read as %s from %s - %s - requires confirmation"
              % (u.get("field"), u.get("value"), u.get("source"), str(u.get("reason") or "").replace(";", ","))
              for u in _json_or(fields.get(ER.UNVERIFIED_AMOUNTS_KEY)) or [] if isinstance(u, dict)]
    # a date a claim document writes with the date of loss's day / month but another YEAR: kept as
    # written (quotations never rewritten), named for review -- any profile, any document
    from backend.rag.evidence_normalize import year_conflicts
    notes += ["DATE_YEAR_REVIEW: %s writes the date %s - its year differs from the date of loss on record "
              "(%s) - the source is kept as written, confirm the date" % (y["document"], y["written"], y["canonical_year"])
              for y in year_conflicts(_passages, fields.get("date_of_loss"))]
    for _key, _val in ((ER.IDENTIFIER_KEY, _ids), (ER.EVENT_KEY, _events)):
        if _val:
            fields[_key] = _json.dumps(_val, ensure_ascii=False)
            prov[_key] = {"source": "repo:multi"}
        else:
            fields.pop(_key, None)
            prov.pop(_key, None)
    if notes:
        fields["_fact_conflicts"] = "; ".join(notes)
        prov["_fact_conflicts"] = {"source": "repo:multi"}
    else:
        fields.pop("_fact_conflicts", None)
        prov.pop("_fact_conflicts", None)
    return sc


def reference_conflicts(repo: Dict[str, Any], fields: Dict[str, str],
                        prov: Dict[str, Any]) -> List[str]:
    """FACT_CONFLICT: a case reference a document prints (a handwritten form read
    by OCR) that is not the case record's own. The case record's stands."""
    ref = str(fields.get("ref_no") or "").strip()
    if not ref or str((prov.get("ref_no") or {}).get("source") or "") not in _PROTECTED_SOURCES:
        return []
    key = lambda v: re.sub(r"[^A-Z0-9]", "", str(v or "").upper())
    other = []
    for c in repo_get_all(repo, "akg_ref"):
        v = str(c.get("value") or "").strip()
        if v and key(v) != key(ref) and (v, c.get("source")) not in other:
            other.append((v, c.get("source")))
    if not other:
        return []
    return ["FACT_CONFLICT: case reference stated as %s (case record) / %s - the case record's "
            "reference is used" % (ref, " / ".join("%s (%s)" % o for o in other))]


# ── Kind of loss (COMMON): does the evidence describe physical damage? ──────
# Decided from the REPORTED facts (the cause as recorded, the structured loss
# nature, the affected items' names) -- never from narrative prose, which may
# say "not physical damage" and trip a word match. Drives wording only: a
# preamble never claims a "physical inspection of the affected property" or
# "photographs evidencing the damage" for cash reported stolen.
PHYSICAL_DAMAGE, NON_PHYSICAL_LOSS, MIXED_LOSS, LOSS_UNRESOLVED = (
    "PHYSICAL_DAMAGE", "NON_PHYSICAL_LOSS", "MIXED_LOSS", "UNRESOLVED")
_NONPHYS_RE = re.compile(r"theft|stolen|steal|robber|burglar|dacoit|pilfer|snatch|missing|"
                         r"\bcash\b|\bmoney\b|currency|fraud|embezzl|misappropriat|"
                         r"infidelity|fidelity|house-?\s*breaking", re.I)
_PHYS_RE = re.compile(r"fire|burn|smoke|flood|water|inundat|short[\s-]*circuit|breakdown|"
                      r"damag|crack|collapse|explosi|lightning|storm|cyclone|impact|burst|"
                      r"\bhit\b|struck|collid|collision|"
                      r"leak|rain|earthquake|landslide|overheat|failure|broken|"
                      r"break-?in|lock\s+(?:was\s+)?broken", re.I)
_LOSS_KIND_KEYS = ("cause_of_loss_brief", "cause_of_loss_short", "cause_of_loss",
                   "nature_of_loss", "type_of_loss", "affected_item_name")


def loss_kind(fields: Dict[str, Any]) -> str:
    """PHYSICAL_DAMAGE / NON_PHYSICAL_LOSS / MIXED_LOSS / UNRESOLVED."""
    import json as _json
    parts = [str(fields.get(k) or "") for k in _LOSS_KIND_KEYS]
    try:
        sem = _json.loads(fields.get("fire_semantic") or "null") or {}
        if isinstance(sem, dict):
            parts.append(str(sem.get("loss_nature") or ""))
            pm = sem.get("property_match") if isinstance(sem.get("property_match"), dict) else {}
            parts.append(str(pm.get("damaged_items") or ""))
    except (ValueError, TypeError):
        pass
    for r in _item_rows(_json_or(fields.get("item_quantities"))):
        parts.append(r["name"])
    txt = " ".join(parts)
    nonphys, phys = bool(_NONPHYS_RE.search(txt)), bool(_PHYS_RE.search(txt))
    return (MIXED_LOSS if nonphys and phys else NON_PHYSICAL_LOSS if nonphys
            else PHYSICAL_DAMAGE if phys else LOSS_UNRESOLVED)


def _json_or(v: Any) -> Any:
    if isinstance(v, str):
        try:
            import json as _json
            return _json.loads(v)
        except (ValueError, TypeError):
            return None
    return v


# ── Policy identity, period and validity (COMMON: every department) ─────────
_ANY_DATE_RE = re.compile(
    r"(?<!\d)\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)|(?<!\d)\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}(?!\d)"
    r"|(?<!\d)\d{1,2}\s*(?:st|nd|rd|th)?[\s-]+[A-Za-z]{3,9}\.?,?[\s-]+(?:\d{4}|\d{2})(?!\d)")
POLICY_VALID, POLICY_NOT_VALID, POLICY_UNRESOLVED = "valid", "not_valid", "unresolved"


def period_dates(v: Any) -> List[Tuple[int, int, int]]:
    """Every date in a policy-period value, in order ((y, m, d) tuples)."""
    return [k for k in (_date_key(m.group(0)) for m in _ANY_DATE_RE.finditer(str(v or ""))) if k]


def _pno_key(v: Any) -> str:
    return re.sub(r"[\W_]+", "", str(v or "")).upper()


def _same_policy(a: Any, b: Any) -> bool:
    """Same policy number; one printed with a renewal / endorsement suffix is
    the same policy (as scalar_conflicts)."""
    ka, kb = _pno_key(a), _pno_key(b)
    return bool(ka and kb and (ka in kb or kb in ka))


def _dmy(k: Tuple[int, int, int]) -> str:
    return "%02d-%02d-%04d" % (k[2], k[1], k[0])


def apply_policy_identity(repo: Dict[str, Any], fields: Dict[str, str],
                          prov: Dict[str, Any], api_display: bool = False) -> Dict[str, Any]:
    """Which policy the report speaks for, its period, and whether it was in
    force on the date of loss -- decided from EVIDENCE, never silently.

    * PERIOD: the policy schedule's own period of insurance is the policy
      evidence for its period. When the schedule read AS the policy is the
      printed policy number and states a different period than the value
      held (the website API's case-registration dates), the schedule's
      period prints; the other value is kept in provenance and reported as a
      FACT_CONFLICT. A surveyor's own edit is never replaced.
      `api_display` (the Fire ILA's API display precedence): a website-API period
      STAYS in the field; the schedule's differing period is kept in provenance
      (`document_value`) and `_policy_identity['document_period']`, named in the
      FACT_CONFLICT, and validity is still decided on the schedule's period (display
      precedence is not contractual evidence).
    * REFERENCES: a claim document naming a DIFFERENT policy number is kept
      as a reference, never adopted.
    * VALIDITY: date of loss vs that period. Outside it while the evidence
      points elsewhere (a different policy reference, a different period)
      -> UNRESOLVED, never "valid" and never "not valid".

    Writes fields['_policy_identity'] (surveyor-facing JSON, read by the
    Fire composer's validity paragraph). Mutates in place; returns it."""
    import json as _json
    docs = repo.get("documents") or {} if repo else {}
    sched = _schedule_docs(repo or {})
    printed_no = str(fields.get("policy_no") or "").strip()
    held = str(fields.get("policy_period") or "").strip()
    held_src = str((prov.get("policy_period") or {}).get("source") or "")
    s_fn, s_no, s_per = "", "", []
    for fn in schedule_order(repo or {}, sched):
        f = (docs.get(fn) or {}).get("fields") or {}
        per = period_dates(f.get("policy_period"))
        if len(per) < 2:
            continue
        if printed_no and f.get("policy_no") and not _same_policy(printed_no, f.get("policy_no")):
            continue
        s_fn, s_no, s_per = fn, str(f.get("policy_no") or "").strip(), per
        break
    notes: List[str] = []
    period = period_dates(held)
    doc_period = ""
    if api_display and s_per and held_src in ("website_api", "api") and len(period) >= 2 \
            and (period[0], period[-1]) != (s_per[0], s_per[-1]):
        doc_period = "From %s To %s" % (_dmy(s_per[0]), _dmy(s_per[-1]))
        notes.append("FACT_CONFLICT: policy period stated as %s to %s (%s) / %s to %s (website API) "
                     "- the case record's period is displayed, the policy schedule's period "
                     "requires confirmation" % (_dmy(s_per[0]), _dmy(s_per[-1]), s_fn,
                                                _dmy(period[0]), _dmy(period[-1])))
        prov["policy_period"] = dict(prov.get("policy_period") or {}, document_value=doc_period,
                                     document_source="repo:" + s_fn)
        period = s_per                   # the policy analysis reads the contract's period
    elif s_per and held_src not in ("manual", "user_saved") and (
            len(period) < 2 or (period[0], period[-1]) != (s_per[0], s_per[-1])):
        new = "From %s To %s" % (_dmy(s_per[0]), _dmy(s_per[-1]))
        if len(period) >= 2:
            notes.append("FACT_CONFLICT: policy period stated as %s to %s (%s) / %s to %s (%s) "
                         "- the policy schedule's period is printed"
                         % (_dmy(s_per[0]), _dmy(s_per[-1]), s_fn, _dmy(period[0]),
                            _dmy(period[-1]), "website API" if held_src in ("website_api", "api")
                            else held_src or "earlier value"))
        fields["policy_period"] = new
        prov["policy_period"] = {"source": "repo:" + s_fn, "rule": "policy schedule period",
                                 "replaced_value": held, "replaced_source": held_src}
        period = s_per
    refs = []
    for c in repo_get_all(repo or {}, "policy_no"):
        v, src = str(c.get("value") or "").strip(), str(c.get("source") or "")
        if v and src not in sched and printed_no and not _same_policy(v, printed_no) \
                and all(r["policy_no"] != v for r in refs):
            refs.append({"policy_no": v, "doc": src,
                         "doc_type": str(c.get("doc_type") or "")})
    loss = _date_key(fields.get("date_of_loss"))
    status = ""
    if loss and len(period) >= 2:
        inside = period[0] <= loss <= period[-1]
        other_period = held_src in ("website_api", "api") and s_per and len(period_dates(held)) >= 2 \
            and (period_dates(held)[0], period_dates(held)[-1]) != (s_per[0], s_per[-1])
        status = (POLICY_VALID if inside else
                  POLICY_UNRESOLVED if (refs or other_period) else POLICY_NOT_VALID)
        if status == POLICY_UNRESOLVED:
            notes.append("POLICY_VALIDITY_UNRESOLVED: the date of loss %s falls outside the "
                         "period %s to %s of the policy supplied%s - %s"
                         % (_dmy(loss), _dmy(period[0]), _dmy(period[-1]),
                            " (%s)" % s_fn if s_fn else "",
                            ", ".join("%s refers to policy %s" % (r["doc"], r["policy_no"])
                                      for r in refs) or "another source states another period"))
    ident = {"policy_no": printed_no, "period": [_dmy(period[0]), _dmy(period[-1])]
             if len(period) >= 2 else [], "period_source": str((prov.get("policy_period") or {})
                                                              .get("source") or ""),
             "schedule_doc": s_fn, "schedule_policy_no": s_no,
             "replaced_period": held if fields.get("policy_period") != held else "",
             "document_period": doc_period,
             "references": refs, "loss_date": _dmy(loss) if loss else "", "validity": status}
    fields["_policy_identity"] = _json.dumps(ident, ensure_ascii=False)
    prov["_policy_identity"] = {"source": "repo:multi"}
    if notes:
        prev = [p.strip() for p in str(fields.get("_fact_conflicts") or "").split(";")
                if p.strip() and not p.strip().startswith(("POLICY_VALIDITY_UNRESOLVED",
                                                           "FACT_CONFLICT: policy period"))]
        fields["_fact_conflicts"] = "; ".join(prev + notes)
        prov["_fact_conflicts"] = {"source": "repo:multi"}
    return ident


def verified_conflicts(conflicts: List[Dict[str, Any]], verified_text: str) -> List[Dict[str, Any]]:
    """The rating conflicts that remain after a HUMAN reading: the surveyor's
    own affected-item text (typed after checking the document image) states
    the value verified. A document whose readings include that value keeps
    only it -- its other readings were misreads; a document stating another
    value still disagrees and is still reported. A value no document states
    settles nothing."""
    stated: Dict[str, set] = {}
    for u, v, _ in _spec_hits(verified_text):
        stated.setdefault(u, set()).add(v)
    out = []
    for c in conflicts or []:
        vs = stated.get(c.get("unit"))
        if not vs or len(vs) != 1:
            out.append(c)
            continue
        good = next(iter(vs))
        has_good = {d for r in c.get("readings") or [] if r.get("value") == good
                    for d in r.get("docs") or []}
        readings = [{"value": r["value"], "docs": docs} for r in c.get("readings") or []
                    for docs in [[d for d in r.get("docs") or []
                                  if r.get("value") == good or d not in has_good]] if docs]
        if len({r["value"] for r in readings}) > 1:
            out.append(dict(c, readings=readings))      # every other key (labels) kept
    return out


def strip_contested(text: str, conflicts: List[Dict[str, Any]]) -> str:
    """`text` without any rating the documents dispute (see
    spec_conflicts). The disputed values are reported, never printed as
    a settled specification."""
    t = str(text or "")
    for c in conflicts or []:
        for r in c.get("readings") or []:
            t = re.sub(r"(?<![\d.,])%s\s*%s(?![a-z])" % (
                re.escape(r["value"]), _unit_re(c["unit"])),
                "", t, flags=re.I)
    t = re.sub(r"[ \t]*,[ \t]*(?=[,)])", "", t)          # 'kW, )' / ', ,'
    t = re.sub(r"\([ \t]*,[ \t]*", "(", t)                # '(, 1440'
    t = re.sub(r"[ \t]*\([ \t]*\)", "", t)                # '()' left empty
    return re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", re.sub(r"[ \t]{2,}", " ", t))).strip()


fire_strip_contested = strip_contested      # the Fire composer's name for it


def fill_fire_fields(repo: Dict[str, Any], fields: Dict[str, str],
                     prov: Dict[str, Any]) -> None:
    """Fire exact fields from the repo. Mutates in place. Never overwrites an
    API value or a manual edit; a value the documents no longer support is
    removed rather than left behind from an earlier run."""
    import json as _json

    def _put(key: str, value: Any, cand: Optional[Dict[str, Any]]) -> None:
        if _is_protected(prov, key):
            return
        if value in (None, "", [], {}) or cand is None:
            fields.pop(key, None)
            prov.pop(key, None)
            return
        fields[key] = value
        prov[key] = _fire_prov(cand)

    # POLICY facts: the one Fire policy read. When a document was read AS the
    # schedule, only schedule documents speak for the policy -- a claim form
    # the classifier called POLICY never supplies the risk location.
    schedule = _schedule_docs(repo)
    _rank = {fn: i for i, fn in enumerate(schedule_order(repo, schedule))}
    for rkey, fkey in (("fire_occupancy", "fire_policy_occupancy"),
                       ("risk_location", "fire_risk_location")):
        cands = _fire_cands(repo, rkey, True)
        if schedule:
            cands = [c for c in cands if c.get("source") in schedule]
        # The printed schedule speaks for the policy before a document that
        # only quotes it (an endorsement still leads: it amends the schedule).
        cands.sort(key=lambda c: (0 if c.get("doc_type") == "ENDORSEMENT" else 1,
                                  _rank.get(c.get("source"), 99)))
        c = (cands or [None])[0]
        _put(fkey, re.sub(r"[ \t]+", " ", str(c["value"])).strip() if c else "", c)

    _notes: List[str] = []
    # PLACE OF LOSS vs where the property was surveyed vs where it was repaired.
    _loss, _survey, _repair, _lnote, _lsrc = _fire_locations(repo, fields, schedule, case_record(fields, prov))
    _put("fire_loss_location", _loss, {"source": _lsrc} if _loss else None)
    _put("fire_survey_location", _survey, {"source": "multi"} if _survey else None)
    _put("fire_repair_location", _repair, {"source": "multi"} if _repair else None)
    # Not an amount: the loss-location note is a surveyor coverage note.
    # (_amount_discrepancies is read by the narrative as a LOSS AMOUNT line.)
    _cov_prev = [p.strip() for p in str(fields.get("_coverage_notes") or "").split(";")
                 if p.strip() and not _FIRE_OWN_NOTE_RE.match(p.strip())]
    if _lnote or _cov_prev:
        fields["_coverage_notes"] = "; ".join(dedupe_notes(_cov_prev + ([_lnote] if _lnote else [])))
        prov.setdefault("_coverage_notes", {"source": "repo:multi"})
    else:
        fields.pop("_coverage_notes", None)
    # PROPERTY: insured items the policy lists that the claim names.
    _cov = _fire_covered_items(repo, schedule)
    _put("fire_covered_items", _json.dumps(_cov, ensure_ascii=False) if _cov else "",
         {"source": "multi"} if _cov else None)
    # Ratings the documents state differently: reported (the common
    # reconciliation notes them for the surveyor), never resolved. The Fire
    # ILA prints them as one Observations point and strips them from the item.
    _conf = spec_conflicts(repo, schedule)["conflicts"]
    _put("fire_spec_conflicts", _json.dumps(_conf, ensure_ascii=False) if _conf else "",
         {"source": "multi"} if _conf else None)

    # STOCK: all three figures from ONE document (the one stating most of
    # them). Another document's different figures are flagged, never merged.
    by_doc: Dict[str, Dict[str, Any]] = {}
    for rk, _fk in _FIRE_STOCK_KEYS:
        for c in _fire_cands(repo, rk, False):
            by_doc.setdefault(str(c.get("source") or ""), {})[rk] = c
    # most figures first; documents stating as many: their content order, never their names
    best = min(by_doc, key=lambda d: (-len(by_doc[d]), content_key(repo, d))) if by_doc else ""
    for rk, fk in _FIRE_STOCK_KEYS:
        c = by_doc.get(best, {}).get(rk)
        _put(fk, _format_amount(c["value"]) if c else "", c)
    for doc, vals in by_doc.items():
        if doc != best and any(_digits(v["value"]) != _digits(
                (by_doc[best].get(rk) or {}).get("value")) for rk, v in vals.items()):
            _notes.append("FIRE_STOCK_FIGURES_DIFFER: %s states stock figures that "
                          "differ from %s - taken from %s only" % (doc, best, best))
    _t, _d, _s = (_amount_value(fields.get(fk)) for _rk, fk in _FIRE_STOCK_KEYS)
    if _t is not None and _d is not None and _s is not None and _d + _s != _t:
        _notes.append("FIRE_STOCK_ARITHMETIC: damaged %s + safe %s does not equal "
                      "the total %s stated in %s - printed as stated"
                      % (fields.get("fire_stock_damaged"), fields.get("fire_stock_safe"),
                         fields.get("fire_stock_total"), best))

    # CLAIMED CONTENTS: ONE claim document's list (the one carrying the most
    # figures), never the policy, never two lists added together.
    lists = [c for c in _fire_cands(repo, "claimed_contents", False)
             if isinstance(c.get("value"), list)]
    best_list = min(lists, key=lambda c: (-sum(
        1 for r in c["value"] if isinstance(r, dict) and _digits(r.get("amount"))),
        content_key(repo, str(c.get("source") or ""))), default=None)
    rows = []
    for r in (best_list or {}).get("value") or []:
        if isinstance(r, dict) and str(r.get("description") or "").strip():
            rows.append({"description": re.sub(r"\s+", " ", str(r["description"])).strip(),
                         "amount": _format_amount(r.get("amount"))})
    _put("fire_claimed_contents", _json.dumps(rows, ensure_ascii=False) if rows else "",
         best_list)

    # TIME OF LOSS: the most direct account that states one.
    from backend.rag.fact_semantics import loss_time_supported
    _time_candidates = _fire_cands(repo, "time_of_loss", False)
    tl = sorted((c for c in _time_candidates if loss_time_supported(repo, c)),
                key=lambda c: (_FIRE_TIME_ORDER.index(c.get("doc_type"))
                               if c.get("doc_type") in _FIRE_TIME_ORDER else 99))
    # FIRE-1 real-document correction: readings no clause places (a form cell, a paraphrase) that
    # independently agree -- '10 PM', 'about 10:00 PM', '2200 hrs' -- with no incompatible reading
    # and none placed in a meeting / survey clause corroborate one time of loss; compatible
    # readings are never a conflict. Only a reading INCOMPATIBLE with the chosen time (or one
    # placed elsewhere) is named.
    from backend.rag.fact_semantics import loss_time_context
    from backend.rag.evidence_normalize import time_relation, DIFFERENT, UNKNOWN as _TU
    _ctx = {id(c): loss_time_context(repo, c) for c in _time_candidates}
    if not tl:
        _unpl = [c for c in _time_candidates if _ctx[id(c)] == "unplaced"]
        if len({str(c.get("source") or "") for c in _unpl}) >= 2 and not any(
                _ctx[id(c)] == "other" for c in _time_candidates) and all(
                time_relation(a["value"], b["value"]) not in (DIFFERENT, _TU) for a in _unpl for b in _unpl):
            tl = sorted(_unpl, key=lambda c: (_FIRE_TIME_ORDER.index(c.get("doc_type"))
                                              if c.get("doc_type") in _FIRE_TIME_ORDER else 99))
            from backend.rag.evidence_normalize import parse_time as _pt
            _t0 = _pt(tl[0]["value"])
            _disp = tl[0]["value"]
            if _t0 and _t0["meridiem_known"]:
                _h, _mi = divmod(_t0["minutes"], 60)
                _disp = "%s%d:%02d %s" % ("Approximately " if _t0["approximate"] else "", (_h % 12) or 12, _mi,
                                         "PM" if _h >= 12 else "AM")
            tl = [dict(tl[0], value=_disp, read_as=tl[0]["value"],
                       basis="corroborated by %d documents" % len({str(c.get("source") or "") for c in _unpl}))]
    _put("fire_time_of_loss", str(tl[0]["value"]).strip() if tl else "",
         tl[0] if tl else None)
    _withheld = [c for c in _time_candidates if c not in tl and not (tl and c.get("source") == tl[0].get("source")
                                                                     and c.get("value") == tl[0].get("value"))]
    _incompatible = [c for c in _withheld if not tl or time_relation(c["value"], tl[0]["value"]) in (DIFFERENT, _TU)]
    if _incompatible and (tl or len(_withheld) > 1):
        fields['_coverage_notes'] = '; '.join(filter(None, [fields.get('_coverage_notes'),
            'FACT_CONFLICT: time of loss requires confirmation - unrelated event times were withheld']))
    # The time the loss was INTIMATED as (the claim intimation's "date of loss ...
    # approx 6:15 am") is a different fact from the time a witness NOTICED fire or
    # smoke: both are kept, neither is merged into one event time.
    ti = None
    for c in sorted((c for c in repo_get_all(repo, "date_of_loss")
                     if c.get("source") not in schedule and _FIRE_TIME_IN_TEXT.search(
                         str(c.get("value") or ""))),
                    key=lambda c: (_FIRE_INTIMATED_ORDER.index(c.get("doc_type"))
                                   if c.get("doc_type") in _FIRE_INTIMATED_ORDER else 99)):
        ti = c
        break
    _put("fire_time_intimated",
         _FIRE_TIME_IN_TEXT.search(str(ti["value"])).group(0).strip(" .,") if ti else "", ti)
    # WHO gave the eyewitness statement, as the statement itself records it (a
    # designation such as "Security Guard"). A contact person, or whoever was
    # present at the survey, is never taken to be its author.
    # Several statements by different makers: every maker, in the documents' content order
    # (never the first file name's alone) -- each statement's own record names its maker.
    _sbs = sorted((c for c in repo_get_all(repo, "statement_by")
                   if str(c.get("value") or "").strip() and c.get("source") not in schedule),
                  key=lambda c: content_key(repo, str(c.get("source") or "")))
    sb = _sbs[0] if _sbs else None
    _makers = list(dict.fromkeys(re.sub(r"\s+", " ", str(c["value"])).strip() for c in _sbs))
    _put("fire_statement_by", " / ".join(_makers), sb)

    # This writer owns the FIRE_ notes here: replace its own, keep the rest.
    _prev = [p.strip() for p in str(fields.get("_amount_discrepancies") or "").split(";")
             if p.strip() and not _FIRE_OWN_NOTE_RE.match(p.strip())]
    if _notes or _prev:
        fields["_amount_discrepancies"] = "; ".join(dedupe_notes(_prev + _notes))
        prov.setdefault("_amount_discrepancies", {"source": "repo:multi"})
    else:
        fields.pop("_amount_discrepancies", None)

    # The reported-loss brief the ONE relevance stage judges policy rows
    # against (doc_repo._LOSS_CTX_FIELDS). Built from claim evidence only,
    # item NAMES and no figures -- applicability is never judged from amounts.
    parts: List[str] = []
    cause = str(fields.get("cause_of_loss_brief") or "").strip()
    # the mechanism as the CLAIM documents describe it: the case record's cause is a
    # display value and never stands in for it (a Fire-department case is not a fire)
    doc_causes = list(dict.fromkeys(
        re.sub(r"\s+", " ", str(c.get("value") or "")).strip() for c in repo_get_all(repo, "cause_of_loss_short")
        if c.get("source") not in schedule and str(c.get("value") or "").strip()))[:3]
    if doc_causes:
        fields["_fire_documented_cause"] = " / ".join(doc_causes)
        prov["_fire_documented_cause"] = {"source": "repo:multi"}
    else:
        fields.pop("_fire_documented_cause", None)
        prov.pop("_fire_documented_cause", None)
    if cause and doc_causes:
        parts.append("Case record cause (display value): " + cause)
        parts.append("Cause as the claim documents describe it: " + " / ".join(doc_causes))
    else:
        if not cause:
            _c = repo_get(repo, "cause_of_loss_short", prefer_doc_types=["JIR"])
            cause = str(_c[0]).strip() if _c and _c[0] else ""
        if cause:
            parts.append("Reported cause: " + cause)
    names: List[str] = []
    if str(fields.get("affected_item_name") or "").strip():
        names.append(str(fields["affected_item_name"]).strip())
    _items = pick_loss_item_list(repo)
    for r in (_items[0] if _items else None) or []:
        if isinstance(r, dict) and str(r.get("item") or "").strip():
            names.append(_item_line({"name": str(r.get("item") or "").strip(),
                                     "spec": str(r.get("specification") or "").strip(),
                                     "qty": "", "unit": "", "category": ""}))
    names += [r["description"] for r in rows]
    if names:
        parts.append("Damaged / claimed property: " + "; ".join(dict.fromkeys(names)))
    if best:
        parts.append("A stock statement reports stock damaged in this loss and "
                     "stock that remained safe.")
    _stmt: List[str] = []
    for c in repo_get_all(repo, "statement_summary"):
        v = c.get("value")
        _stmt += [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x or "").strip()]
    if _stmt:
        parts.append("Statement: " + " / ".join(_stmt[:4]))
    if parts:
        fields["_fire_loss_brief"] = "\n".join(parts)
        prov["_fire_loss_brief"] = {"source": "repo:multi"}
    else:
        fields.pop("_fire_loss_brief", None)


# ═════════════════════════════════════════════════════════════════════════════
# Fire ILA: READ-TIME evidence (zero AI, deterministic, idempotent)
# Computed from the stored repo every time the Fire ILA is read (the Builder's GET
# and report generation alike), so a case prepared before these rules gets them
# without a re-extraction. Nothing here is printed by itself; it is what the Fire
# composer reads to keep evidence roles apart.
# ═════════════════════════════════════════════════════════════════════════════
FIRE_ITEM_SOURCE_KEY = "fire_item_rows_source"     # structured affected-item rows (JSON)
STATEMENT_DETECTED_KEY = "_statement_detected"     # statement_fidelity.DETECTED_KEY
APPOINTMENT_KEY = "_appointment_evidence"          # the appointment mail's own date(s)
INCIDENT_LOCATIONS_KEY = "_incident_locations"     # claim documents' place-of-incident readings
CLAIM_BILL_CHECK_KEY = "_claim_bill_check"         # the claim bill's arithmetic (surveyor only)
_VERIFY_NOT_RE = re.compile(r"\b(?:physically\s+)?not\s+(?:been\s+)?(?:physically\s+)?verified\b|"
                            r"\bunverified\b|\bnot\s+physically\s+(?:seen|inspected|checked)\b|"
                            r"\bunavailable\b|\bnot\s+available\b|\bremoved\s+before\s+(?:our\s+)?inspection\b|"
                            r"\btook\s+away\s+the\s+damaged\b|"
                            r"\b(?:broken|damaged|original)\s+(?:panels?|modules?|plates?)\s+"
                            r"(?:were\s+)?(?:taken|carried)\s+away\b", re.I)
_VERIFY_PART_RE = re.compile(r"\b(?:partly|partially)\s+(?:physically\s+)?verified\b", re.I)
_VERIFY_YES_RE = re.compile(r"\bphysically\s+verified\b|\bverified\s+(?:physically|during|at\s+the\s+time)\b", re.I)
_VERIFY_PHRASE_RE = re.compile(r"\(?\s*(?:physically\s+)?(?:not\s+(?:been\s+)?(?:physically\s+)?verified|"
                               r"unverified|(?:partly|partially)\s+(?:physically\s+)?verified|"
                               r"physically\s+verified)\s*\)?", re.I)


def verification_status(*texts: Any) -> str:
    """NOT_PHYSICALLY_VERIFIED / PARTLY_VERIFIED / PHYSICALLY_VERIFIED as the record
    itself words it, '' when it says nothing. A status, never a specification."""
    t = " ".join(str(x or "") for x in texts)
    if _VERIFY_NOT_RE.search(t):
        return "NOT_PHYSICALLY_VERIFIED"
    if _VERIFY_PART_RE.search(t):
        return "PARTLY_VERIFIED"
    if _VERIFY_YES_RE.search(t):
        return "PHYSICALLY_VERIFIED"
    return ""


def _layout_only_edit(p: Any, value: Any) -> bool:
    """True when a 'manual' value differs from the value it replaced by layout only
    (whitespace, list markers, bold markup): an autosave of a hidden field, never the
    surveyor's reading. Only a recorded original can show that."""
    if not isinstance(p, dict) or str(p.get("source") or "") != "manual" or "original_value" not in p:
        return False
    norm = lambda s: re.sub(r"[\s•◦➤*]|</?b>", "", str(s or ""))
    return norm(p.get("original_value")) == norm(value)


# Source roles (source_roles._SIGNALS) of a document that records the insured's OWN loss or property.
_CLAIM_SIDE_ROLES = {"CLAIM_INTIMATION", "INCIDENT_ACCOUNT", "SURVEY_OBSERVATION", "STATEMENT_CONTENT",
                     "MEETING_RECORD", "FORMAL_CLAIM", "REPAIR_ESTIMATE", "TECHNICAL_REPORT", "POLICE_RECORD",
                     "INVENTORY", "FINANCIAL_DOCUMENT", "CARGO_TALLY", "MOVEMENT_RECORD"}
# Extraction fields only a statement or an inspection held at the site (a panchanama) records.
_CLAIM_SIDE_FIELDS = ("statement_by", "statement_summary", "statement_date", "held_in_presence_of",
                      "place_held_at")


def records_insured_loss(repo: Dict[str, Any], name: str) -> bool:
    """True when the document positively records THIS insured's loss or property: a claim-side
    source role, or the record of a statement / an inspection held at the site. A newspaper's
    account of an area's storm damage (no such role, no such record) never is -- its trees,
    crops and roofs are never the insured's affected property."""
    d = (repo.get("documents") or {}).get(name) or {}
    f = d.get("fields") or {}
    return bool(set(d.get("source_roles") or ()) & _CLAIM_SIDE_ROLES
                or any(str(f.get(k) or "").strip() for k in _CLAIM_SIDE_FIELDS))


def _fire_source_item_rows(repo: Dict[str, Any], fields: Dict[str, Any],
                           prov: Dict[str, Any], *, include_supplementary: bool = True) -> List[Dict[str, Any]]:
    """Selected loss rows plus distinct sourced damage components for Fire.

    Quantities/specifications of overlapping items are never combined or added.
    Surveyor/API tables remain protected. Rows are never re-parsed from prose:
     stable row identity (document#position), group, item,
    specification, quantity + unit (raw), the condition as the list records it, the
    verification status the list states, and other documents' condition of the same
    item with their attribution. [] when the printed list is not the structured one
    (an API / manual value, or no structured list)."""
    if _is_protected(prov, "affected_items_specification") and not _layout_only_edit(
            prov.get("affected_items_specification"), fields.get("affected_items_specification")):
        return []
    marker = str(fields.get(AFFECTED_ITEMS_STRUCTURED_KEY) or "").strip()
    # the list the stored report was built from stays its list (a saved decision; a refresh
    # of the report re-picks it)
    picked = pick_loss_item_list(repo, prefer_source=marker) if marker else None
    if not picked or picked[1] != marker:
        return []
    merged, src = picked
    doc = (repo.get("documents") or {}).get(src) or {}
    pages = str((doc.get("field_pages") or {}).get("item_quantities") or "")
    from backend.rag.source_roles import property_evidence
    from backend.rag.report_text import CLIENT_DOC_LABELS
    own = [r for r in ((doc.get("fields") or {}).get("item_quantities") or [])
           if isinstance(r, dict) and property_evidence(r, doc)["relationship"] == "DAMAGED_PROPERTY"
           and str(r.get("equipment_role") or "").upper() not in ("REPLACEMENT", "UNAFFECTED")]
    # another document's recorded DAMAGE of an item of the same name: attributed,
    # never merged as a row; a row that is not affected property (safe / intact
    # stock) is a different item and lends no condition
    others: Dict[str, List[Tuple[str, str]]] = {}
    unavailable_evidence: Dict[str, List[Dict[str, Any]]] = {}
    def equipment_key(row):
        key = _item_key(row)
        if re.search(r"\b(?:solar|pv)\b", key) and re.search(r"\b(?:panels?|modules?|plates?)\b", key):
            return "solar pv modules"
        return key
    schedule = _schedule_docs(repo)
    for c in repo_get_all(repo, "item_quantities"):
        s = str(c.get("source") or "")
        if s == src or s in schedule or not isinstance(c.get("value"), list):
            continue
        odoc = (repo.get("documents") or {}).get(s) or {}
        for r in c["value"]:
            if not isinstance(r, dict) or property_evidence(r, odoc)["relationship"] != "DAMAGED_PROPERTY":
                continue
            cond = str(r.get("condition") or r.get("damage") or "").strip().rstrip(".")
            if verification_status(cond, r.get("context")) == "NOT_PHYSICALLY_VERIFIED":
                unavailable_evidence.setdefault(equipment_key(r), []).append(
                    {"document": s, "page": c.get("pages"), "condition": cond, "context": r.get("context")})
            if cond and _item_key(r):
                lbl = CLIENT_DOC_LABELS.get(str(c.get("doc_type") or "").upper())
                others.setdefault(_item_key(r), []).append(
                    (cond, ("the " + lbl) if lbl else "another claim document"))
    # The SAME reconciliation the printed text received (fill_exact_fields): an OCR
    # misread this document's own digital text disproves, an identifier the claim
    # documents read differently, a rating the documents dispute -- applied to every
    # cell of the row, never resolved here.
    from backend.rag import evidence_reconcile as _ER
    ids = [x for x in (_json_or(fields.get(_ER.IDENTIFIER_KEY)) or []) if isinstance(x, dict)]
    contested = [x for x in (_json_or(fields.get("fire_spec_conflicts")) or []) if isinstance(x, dict)]
    superseded = [m.groupdict() for m in re.finditer(
        r"OCR_VARIANT_SUPERSEDED: (?P<doc>.+?) reads (?P<value>\S+) (?P<unit>\S+) on an OCR page and "
        r"(?P<verified>\S+) (?P=unit) in its own digital text", str(fields.get("_fact_conflicts") or ""))
        if m.group("doc").strip() == src]

    def fix(v: str) -> str:
        for x in superseded:
            v = re.sub(r"(?<![\d.,])%s(?=\s*%s(?![a-z]))" % (re.escape(x["value"]), _unit_re(x["unit"])),
                       x["verified"], v, flags=re.I)
        if ids:
            v = _ER.apply_identifiers(v, ids)[0]
        if contested:
            v = strip_contested(v, contested)
        return re.sub(r"\s{2,}", " ", v).strip()

    out = []
    for i, r in enumerate(own):
        g = lambda *ks: next((fix(re.sub(r"\s+", " ", str(r.get(k))).strip()) for k in ks
                              if str(r.get(k) or "").strip() and str(r.get(k)).strip().lower()
                              not in ("null", "none", "n/a", "na", "-")), "")
        name, cat = g("item", "name", "description"), g("category", "group")
        cond_raw = g("condition", "damage")
        status = verification_status(cond_raw, cat, g("context"))
        extracted_status = str(r.get("verification_status") or "").upper()
        if extracted_status in ("NOT_PHYSICALLY_VERIFIED", "PHYSICALLY_VERIFIED", "PARTLY_VERIFIED"):
            status = extracted_status
        unavailable = unavailable_evidence.get(equipment_key(r), [])
        verification_conflicted = bool(unavailable and status in ("PHYSICALLY_VERIFIED", "PARTLY_VERIFIED"))
        if unavailable and not status:
            status = "NOT_PHYSICALLY_VERIFIED"
        cond = re.sub(r"\s{2,}", " ", _VERIFY_PHRASE_RE.sub(" ", cond_raw)).strip(" ;,-")
        # every DISTINCT condition the documents record for the item, plainly: a condition
        # another one already says ('damaged' beside 'damaged due to windstorm') is dropped,
        # and which document records which stays on the row (condition_sources), never as
        # '(as recorded in ...)' in the printed cell
        extra, sources = [], []
        for c2, lbl in others.get(_item_key(r), []):
            if c2.lower() not in cond.lower() and not verification_status(c2):
                extra.append(c2)
                sources.append({"condition": c2, "document": lbl})
        conds = list(dict.fromkeys(x for x in [cond] + extra if x))
        _stems = [{w[:5] for w in re.findall(r"[a-z]+", c.lower()) if len(w) > 2} for c in conds]
        # the row's own recorded condition always prints first; another document's adds only
        # what no other condition already says
        conds = [c for k, c in enumerate(conds) if (k == 0 and cond) or not any(
            k != j and _stems[k] and (_stems[k] < _stems[j] or (_stems[k] == _stems[j] and j < k))
            for j in range(len(conds)))]
        joined = "; ".join(c[:1].upper() + c[1:].rstrip(". ") for c in conds)
        row = {"row_id": "%s#%d" % (src, i + 1), "source_document": src, "source_page": pages,
               "source_index": i + 1, "group": cat, "item": name,
               "specification": g("specification", "spec", "model", "make_model"),
               "quantity": g("quantity", "qty"), "unit": g("unit", "uom"),
               "condition": joined,
               "condition_sources": sources,
               "condition_basis": "as_recorded", "verification_status": status,
               # words the extraction itself flagged as probable misreadings (kept, never replaced)
               "reading_uncertain": [str(w) for w in (r.get("reading_uncertain") or [])
                                     if isinstance(w, str) and w.strip()][:6],
               "suggested_reading": g("suggested_reading"),
               "context": g("context"), "original": json.dumps(r, ensure_ascii=False, sort_keys=True)}
        # a row of a list printed in another language: its own reading as printed and the
        # extraction's English cells BEFORE any reconciliation above (the report-language
        # check compares the two -- a translation, not a reconciliation, question)
        reading = re.sub(r"\s+", " ", str(r.get("source_text") or "")).strip()
        unsure = [str(w).strip() for w in (r.get("translation_uncertain") or [])
                  if isinstance(w, str) and w.strip()][:6] if isinstance(r.get("translation_uncertain"), list) else []
        if unavailable:
            row["verification_evidence"] = unavailable
        if verification_conflicted:
            row["verification_conflicted"] = True
        if reading:
            row["source_text"] = reading
            row["source_english"] = " | ".join(re.sub(r"\s+", " ", str(r.get(k))).strip() for k in (
                "item", "specification", "quantity", "unit", "condition", "category", "context")
                if str(r.get(k) or "").strip() and str(r.get(k)).strip().lower() not in ("null", "none"))
        if unsure:
            row["translation_uncertain"] = unsure
        out.append(row)
    if include_supplementary and fire_repo(repo):
        # Add only clearly distinct damage components. Shared identity words
        # make a candidate a reconciliation question, never an automatic union.
        # Each added row keeps its own source, quantity and verification status.
        from backend.rag.narrative_guard import _tkey
        from backend.rag.statement_fidelity import statement_views, HUMAN_APPROVED, AUTO_VERIFIED, COMPLETE
        views = statement_views(fields, prov)
        verified_docs = {str(v["record"].get("source_document") or "") for v in views
                         if v.get("verification") in (HUMAN_APPROVED, AUTO_VERIFIED) and v.get("content") == COMPLETE}
        pending = {d["document"] for d in statement_detection(repo)} - verified_docs
        pending |= {str(v["record"].get("source_document") or "") for v in views
                    if v.get("verification") not in (HUMAN_APPROVED, AUTO_VERIFIED) or v.get("content") != COMPLETE}
        def identity(row):
            return {_tkey(w) for w in re.findall(r"[a-z]+", str(row.get("item") or "").lower())
                    if w not in ("the", "damaged", "original", "associated", "supporting")}
        identities = [identity(r) for r in out]
        for candidate in sorted(repo_get_all(repo, "item_quantities"),
                                key=lambda c: content_key(repo, str(c.get("source") or ""))):
            document_name = str(candidate.get("source") or "")
            if not document_name or document_name == src or document_name in schedule or document_name in pending:
                continue
            # only a document recording THIS insured's loss lends a component: a newspaper
            # report of storm damage in the area never makes trees, crops or other people's
            # roofs the insured's affected property
            if not records_insured_loss(repo, document_name):
                continue
            candidate_fields = dict(fields, **{AFFECTED_ITEMS_STRUCTURED_KEY: document_name})
            for extra_row in _fire_source_item_rows(repo, candidate_fields, prov, include_supplementary=False):
                words = identity(extra_row)
                if not words or any(words & other for other in identities):
                    continue
                if re.match(r"\s*(?:new|replacement)\b", str(extra_row.get("item") or ""), re.I):
                    continue
                extra_row["supplementary_component"] = True
                out.append(extra_row)
                identities.append(words)
    if include_supplementary:
        for row in out:
            st = equipment_status(repo, row, _schedule_docs(repo))
            if st:
                row["equipment_status"], row["equipment_status_basis"] = st
                row["condition"] = st[0] + (". Recorded condition: " + row["condition"] if row.get("condition") else "")
    return out


# The equipment ROLE every claim document records for a row's item (extraction
# `equipment_role`): an original part reported / found damaged, a part SUPPLIED for the
# repair (replacement / conversion), or a part recorded sound. A part bought for the repair
# is never an originally damaged item because a list names it.
_EQUIP_STOP = {"with", "and", "the", "of", "for", "new", "old", "a", "an", "set", "nos", "no"}
_CONVERSION_RE = re.compile(r"conver|upgrad|modif|retrofit|kit", re.I)
_INSTALL_RE = re.compile(r"adapt|o[\s-]?ring|gasket|fitting|bracket|accessor|bolt|clamp|seal", re.I)


def _equip_tokens(name: str) -> set:
    n = re.sub(r"([a-z])\s+(\d)", r"", str(name or "").lower())
    out = set()
    for t in re.findall(r"[a-z0-9]+", n):
        if t in _EQUIP_STOP or len(t) < 2:
            continue
        out.add(t.replace("o", "0") if re.search(r"\d", t) else t[:5])
    return out


def _equip_same(a: str, b: str) -> bool:
    """One item named twice ('Harness Engine' / 'Engine Harnes', 'PS0601 conversion kit' /
    'PSO601'): every token of the shorter name is in the longer one (stem / one misread
    letter / O-for-0 in an identifier)."""
    ta, tb = _equip_tokens(a), _equip_tokens(b)
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)

    def has(t):
        return t in long_ or any(len(t) == len(u) >= 3 and t.isalpha() and u.isalpha()
                                 and sum(x != y for x, y in zip(t, u)) == 1 for u in long_)
    return all(has(t) for t in short)


def equipment_status(repo: Dict[str, Any], row: Dict[str, Any], schedule: set
                     ) -> Optional[Tuple[str, List[Dict[str, str]]]]:
    """(label, basis) of an affected-item row from the equipment roles the claim documents
    record for the same item, or None when no document records a role. Labels:
    original component confirmed damaged / reported defective, replacement component,
    conversion or modification component, associated installation component, condition
    not established. Nothing is removed or counted twice."""
    name = str(row.get("item") or "")
    basis = []
    for c in repo_get_all(repo, "item_quantities"):
        if c.get("source") in schedule or not isinstance(c.get("value"), list):
            continue
        for r in c["value"]:
            if isinstance(r, dict) and _equip_same(name, str(r.get("item") or "")):
                role = str(r.get("equipment_role") or "").upper()
                if role:
                    basis.append({"document": str(c.get("source") or ""), "item": str(r.get("item") or ""),
                                  "role": role, "verification": str(r.get("verification_status") or "").upper(),
                                  "condition": str(r.get("condition") or "")})
    roles = {b["role"] for b in basis}
    # Only where a part SUPPLIED for the repair is recorded for this item does the role need
    # stating: elsewhere (an ordinary damage list) the row's presentation is left alone --
    # a same-named item in another place recorded sound is a different item, not a dispute.
    if "REPLACEMENT" not in roles:
        return None
    names = name + " " + " ".join(b["item"] for b in basis)
    if "ORIGINAL_DAMAGED" not in roles:
        kind = ("Conversion / modification component" if _CONVERSION_RE.search(names) else
                "Associated installation component" if _INSTALL_RE.search(name) else
                "Replacement component")
        return kind + " (supplied for the repair; not an original damaged part)", basis
    if "UNAFFECTED" in roles:
        return ("Condition not established (reported damaged; recorded as checked OK at another "
                "inspection); replaced during repair", basis)
    # never 'confirmed' from a document's wording: a reported defect stays reported
    return "Original component reported defective; replaced during repair", basis


ATTENDEES_KEY = "_survey_attendees"
_HONORIFIC = r"(?i:mr|mrs|ms|shri|sri|smt|kumari|dr)\.?"
_MET_RE = re.compile(r"\bwe\s+met\s+(?:with\s+)?(?P<rest>[^;]{3,200})", re.I)
_ROLE_HEAD_RE = re.compile(r"^(?:the\s+)?(?P<role>(?:[A-Za-z]+\s+){0,3}(?:representative|owner|proprietor|partner|"
                           r"director|manager|executive|guard|engineer|officer|insured|in-?charge|supervisor|"
                           r"staff|employee|operator|accountant))\b[\s.,:\-]*", re.I)
_NAME_RUN_RE = re.compile(r"(?:\b" + _HONORIFIC + r"\s+)?((?:[A-Z][a-z]+)(?:\s+[A-Z][a-z]+){1,3})")


def _name_words_seen(name: str, pool: set) -> List[str]:
    from backend.rag.evidence_reconcile import _word_seen
    return [w for w in re.findall(r"[a-z]+", name.lower()) if not _word_seen(w, pool)]


def survey_attendees(repo: Dict[str, Any], fields: Dict[str, Any], prov: Dict[str, Any]
                     ) -> List[Dict[str, Any]]:
    """The persons a MEETING / INSPECTION record documents as met or present at the survey
    ('Person Present', 'we met the insured representative Mr X'): {name, designation,
    capacity, met, statement_maker, source_document, basis, verification}. Never the case
    record's loss contact, never a person a mail, an FIR or a staff list merely names. A
    name read from an UNRELIABLE transcription keeps only the words another source
    corroborates (an uncorroborated person is not listed at all)."""
    from backend.rag import statement_fidelity as _SF
    from backend.rag.evidence_reconcile import document_reliability, word_pool, _word_seen
    docs = repo.get("documents") or {}
    rec = case_record(fields, prov)
    rel = document_reliability(repo, rec)
    makers = []
    for s in (_SF.container(fields.get(_SF.STATEMENT_KEY)).get("statements") or []):
        if isinstance(s, dict):
            makers.append({"name": _SF.maker_name_latin(s), "role": str(s.get("speaker_role") or "").strip(),
                           "date": str(s.get("statement_date") or "")})
    out: List[Dict[str, Any]] = []
    # one person is ONE attendee, however many records (visits) name them: the later records
    # are added to `source_documents`, never a second row ('X; and X' in an introduction)
    by_name: Dict[str, Dict[str, Any]] = {}
    # Fire ILA: the records in their content order (content_key), never their file names'
    _order = (lambda kv: content_key(repo, kv[0])) if fire_repo(repo) else (lambda kv: kv[0])
    for fn, d in sorted(docs.items(), key=_order):
        f = (d or {}).get("fields") or {}
        roles = set((d or {}).get("source_roles") or [])
        if str((d or {}).get("doc_type") or "").upper() not in ("MOM", "JIR") and "MEETING_RECORD" not in roles:
            continue
        pool = word_pool(repo, rec, exclude=fn) | {w for m in makers for w in re.findall(r"[a-z]{3,}", m["name"].lower())}
        # a person's NAME from a raster (OCR) record needs reliability EARNED -- at least two
        # of its readings corroborated -- or the name itself corroborated elsewhere
        _r = rel.get(fn)
        unreliable = bool(_r) and not (_r["reliable"] and _r["checked"] >= 2)
        cands: List[Tuple[str, str, str]] = []             # (name, designation, capacity)
        for a in f.get("attendees") if isinstance(f.get("attendees"), list) else []:
            # the meeting record's own attendee rows {name, designation, representing}
            if isinstance(a, dict) and str(a.get("name") or "").strip():
                cands.append((str(a["name"]).strip(), str(a.get("designation") or "").strip(),
                              "representative of the insured" if re.search(
                                  r"\binsured\b", str(a.get("representing") or ""), re.I) else ""))
        for e in (f.get("held_in_presence_of") if isinstance(f.get("held_in_presence_of"), list)
                  else [f.get("held_in_presence_of")]):
            e = re.sub(r"\s+", " ", str(e or "")).strip()
            m = re.match(r"^(?:" + _HONORIFIC + r"\s+)?(?P<n>[A-Za-z][A-Za-z .']{2,60}?)\s*(?:[,(\-–]\s*(?P<d>[^)]{2,60})\)?)?$",
                         e, re.I)
            if m:
                cands.append((m.group("n").strip(), (m.group("d") or "").strip(), ""))
        texts = [x for v in f.values() for x in (v if isinstance(v, list) else [v]) if isinstance(x, str)]
        for t in texts:
            for mm in _MET_RE.finditer(t):
                rest = mm.group("rest")
                rh = _ROLE_HEAD_RE.match(rest)
                role = rh.group("role") if rh else ""
                tail = rest[rh.end():] if rh else rest
                nr = next((x for x in _NAME_RUN_RE.finditer(tail)
                           if not _SF._ROLE_WORD_RE.search(x.group(1))), None)
                if nr and nr.start() <= 12:          # the name follows the role, never a later sentence's
                    dm = re.match(r"\s*,\s*((?:[A-Z][A-Za-z]+\s*){1,4})(?=[,.(]|\s+(?:who|of|at|and)\b|$)",
                                  tail[nr.end():])
                    desig_m = dm.group(1).strip() if dm and _SF._ROLE_WORD_RE.search(dm.group(1)) else ""
                    cands.append((nr.group(1), desig_m, role))
        seen = set()
        for name, desig, cap in cands:
            words = name.split()
            if unreliable:
                # only the words another source repeats; edge words nothing repeats go
                while words and _name_words_seen(words[0], pool):
                    words = words[1:]
                while words and _name_words_seen(words[-1], pool):
                    words = words[:-1]
                if len(words) < 2 or _name_words_seen(" ".join(words), pool):
                    continue
                if desig and _name_words_seen(desig, pool):
                    desig = ""
            if len(words) < 2 or any(_SF._ROLE_WORD_RE.search(w) for w in words):
                continue
            nm = " ".join(words)
            key = nm.lower()
            if key in seen:
                continue
            seen.add(key)
            if key in by_name:
                if fn not in by_name[key]["source_documents"]:
                    by_name[key]["source_documents"].append(fn)
                continue
            mk = next((m for m in makers if m["name"] and all(
                any(_word_seen(w, {x}) for x in m["name"].lower().split()) for w in key.split())), None)
            out.append({"name": nm, "designation": desig or (mk["role"] if mk else ""),
                        "capacity": ("representative of the insured"
                                     if re.search(r"insured", cap or "", re.I) and re.search(r"represent", cap or "", re.I)
                                     else cap.lower() if cap else ""),
                        "met": True, "statement_maker": bool(mk), "source_document": fn,
                        "source_documents": [fn],
                        "statement_date": mk["date"] if mk else "",
                        "basis": ("%s records meeting this person" % (CLIENT_DOC_LABELS_SAFE.get(
                            str((d or {}).get("doc_type") or "").upper(), "a meeting record")))
                                 + ("; name corroborated by another source" if unreliable else ""),
                        "verification": "corroborated" if unreliable else "as_recorded"})
            by_name[key] = out[-1]
    return out


CLIENT_DOC_LABELS_SAFE = {"MOM": "the minutes of meeting", "JIR": "the joint inspection report"}


def attendees_text(rows: List[Dict[str, Any]]) -> str:
    """'Qzam Rao, Senior Executive (representative of the insured)' -- for the narrative facts."""
    return "; ".join("%s%s%s" % (r["name"], (", " + r["designation"]) if r.get("designation") else "",
                                 (" (%s)" % r["capacity"]) if r.get("capacity") else "")
                     for r in rows if isinstance(r, dict) and r.get("name"))


def statement_recorded_at_survey(fields: Dict[str, Any], maker: Dict[str, Any]) -> bool:
    """A statement counts as RECORDED during the survey only when its maker is a person the
    survey records as met AND it is dated on a survey day or a meeting record lists a
    statement among the documents collected; otherwise it was OBTAINED."""
    if not (maker and maker.get("statement_maker") and maker.get("met")):
        return False
    from backend.rag.narrative_guard import dates_in, _json_list
    _sv = str(fields.get("date_of_survey") or "")
    survey = set(dates_in(_sv)) | {(int(y), int(m), int(d)) for y, m, d in
                                   re.findall(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", _sv)}
    return bool(survey & set(dates_in(str(maker.get("statement_date") or "")))) or any(
        normalise_doc_name(x).lower().startswith(("statement", "written statement"))
        for x in _json_list(fields.get("documents_collected")))


def statement_detection(repo: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{document, pages, signals}] -- claim documents whose OWN extraction records a
    statement (its maker, date or content), whatever any transcription did."""
    schedule = _schedule_docs(repo)
    out = []
    # The printed eyewitness field on a survey form is not a missing quotation.
    from backend.rag.narrative_guard import passages_from_bundle
    from backend.rag.statement_fidelity import statement_source_role
    source_texts = {}
    if fire_repo(repo):
        for d, _, text in passages_from_bundle(str(repo.get("_cache_bundle") or "")):
            source_texts[d] = source_texts.get(d, "") + "\n" + text
    _order = (lambda kv: content_key(repo, kv[0])) if fire_repo(repo) else (lambda kv: kv[0])
    for name, doc in sorted((repo.get("documents") or {}).items(), key=_order):
        if name in schedule or not isinstance(doc, dict):
            continue
        if source_texts.get(name) and statement_source_role(source_texts[name]):
            continue
        f = doc.get("fields") or {}
        sig = [k.replace("_", " ") for k in ("statement_by", "statement_date", "statement_summary")
               if f.get(k) not in (None, "", [], {})]
        if str(doc.get("doc_type") or "").upper() == "STATEMENT":
            sig.append("statement document")
        if "STATEMENT_CONTENT" in (doc.get("source_roles") or []):
            sig.append("statement content")
        if sig:
            fp = doc.get("field_pages") or {}
            out.append({"document": name, "signals": sig,
                        "pages": str(fp.get("statement_summary") or fp.get("statement_by") or "")})
    return out


# An appointment of the surveyor in a mail's own words ('we hereby appoint you to
# carry out the survey'); the mail header's Sent / Date line dates it.
_APPOINT_RE = re.compile(r"\b(?:hereby\s+)?(?:appoint(?:ed|ing)?|depute[ds]?|assign(?:ed)?|"
                         r"nominat(?:e|ed))\s+(?:you|m/s\.?|akg|the\s+surveyor|your\s+(?:firm|office))\b|"
                         r"\byou\s+(?:are|have\s+been)\s+(?:hereby\s+)?(?:appointed|deputed|assigned|nominated)\b",
                         re.I)
_MAIL_FROM_RE = re.compile(r"(?im)^\s*from\s*:")
_MAIL_DATE_RE = re.compile(r"(?im)^\s*(?:sent|date)\s*:\s*\n?\s*([^\n]{6,70})")
_MONTHS_L = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                                              "sep", "oct", "nov", "dec"))}


def parse_any_date(s: Any) -> str:
    """dd-mm-yyyy of the first date in `s` ('05/10/2026', '5 October 2026',
    'Monday, October 5, 2026 11:32 AM'), '' when none."""
    t = str(s or "")
    m = re.search(r"\b(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{4})\b", t)
    if m:
        return "%02d-%02d-%s" % (int(m.group(1)), int(m.group(2)), m.group(3))
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3,9})\.?,?[\s-]+(\d{4})\b", t)
    if m and m.group(2)[:3].lower() in _MONTHS_L:
        return "%02d-%02d-%s" % (int(m.group(1)), _MONTHS_L[m.group(2)[:3].lower()], m.group(3))
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", t)
    if m and m.group(1)[:3].lower() in _MONTHS_L:
        return "%02d-%02d-%s" % (int(m.group(2)), _MONTHS_L[m.group(1)[:3].lower()], m.group(3))
    return ""


def appointment_evidence(repo: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{date, document, page, excerpt}] -- the date of each mail in the claim
    documents that APPOINTS the surveyor, read from that mail's own header. Never the
    case record's intimation date: an intimation date is not a deputation date."""
    from backend.rag.narrative_guard import passages_from_bundle
    out = []
    for d, p, t in passages_from_bundle(str(repo.get("_cache_bundle") or ""), _schedule_docs(repo)):
        for m in _APPOINT_RE.finditer(t or ""):
            block_start = max([x.start() for x in _MAIL_FROM_RE.finditer(t, 0, m.start())] or [0])
            hdrs = [x for x in _MAIL_DATE_RE.finditer(t, block_start, m.start())]
            date = parse_any_date(hdrs[-1].group(1)) if hdrs else ""
            if date:
                rec = {"date": date, "document": d, "page": p,
                       "excerpt": re.sub(r"\s+", " ", t[m.start():m.start() + 90]).strip()}
                if not any(r["date"] == date and r["document"] == d for r in out):
                    out.append(rec)
                break
    if fire_repo(repo):
        # Fire ILA: the EARLIEST appointing mail first (the original instruction; a later one
        # re-issues or forwards it), equal dates in their content order -- never the order of
        # the file names in the bundle. Several dates are named to the surveyor (read evidence).
        def _when(r):
            m = re.match(r"(\d{2})-(\d{2})-(\d{4})$", str(r.get("date") or ""))
            return (m.group(3), m.group(2), m.group(1)) if m else ("9999", "99", "99")
        out.sort(key=lambda r: (_when(r), content_key(repo, r["document"])))
    return out


_PREMISES_WORDS = {"warehouse", "godown", "shop", "showroom", "store", "outlet", "office", "factory",
                   "premises", "located", "situated", "building", "room", "site", "place", "insured",
                   "unit", "plant", "area", "near", "the", "our", "my", "his", "her", "their", "its",
                   "at", "in", "of", "and", "loss", "fire", "incident", "occurred", "same"}


def incident_locations(repo: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{document, value, doc_type, pages}] -- every claim document's reading of where
    the incident occurred that names a PLACE ('warehouse located at Chandwa'); a bare
    premises word ('my shop') names none and is not a reading."""
    schedule = _schedule_docs(repo)
    out = []
    # every field a claim document's menu records the incident site under (an
    # intimation's 'loss site' included)
    for c in [c for k in ("location_of_loss", "place_of_loss", "loss_site") for c in repo_get_all(repo, k)]:
        v = re.sub(r"\s+", " ", str(c.get("value") or "")).strip()
        if not v or c.get("source") in schedule:
            continue
        if any(r["document"] == str(c.get("source") or "") and r["value"] == v for r in out):
            continue
        names = [w for w in re.findall(r"[a-z]{3,}", v.lower()) if w not in _PREMISES_WORDS]
        if not names and not re.search(r"\b\d{6}\b", v):
            continue
        out.append({"document": str(c.get("source") or ""), "value": v,
                    "doc_type": str(c.get("doc_type") or ""), "pages": str(c.get("pages") or "")})
    # an unreliable transcription's reading that is one misread letter of a reliable
    # document's reading of the same place ('Near FTP' / 'Near ETP') is that reading
    # (_fire_locations names it FIRE_LOCATION_VARIANT) -- never a second incident site
    try:
        from backend.rag.evidence_reconcile import document_reliability
        rel = document_reliability(repo, None)
        from backend.rag.entity_reconcile import canonicalize_text as _canon
        for r in out:
            for e in (rel.get(r["document"]) or {}).get("entity_misreadings") or []:
                nv, ch = _canon(r["value"], [(e["misread"], e["canonical"])], e.get("context") or [])
                if ch:
                    r.setdefault("read_as", r["value"])
                    r["value"] = nv
        good = [r for r in out if (rel.get(r["document"]) or {}).get("reliable", True)]
        for r in out:
            if not (rel.get(r["document"]) or {}).get("reliable", True):
                o = next((g for g in good if _place_variant(r["value"], g["value"])), None)
                if o:
                    r["read_as"], r["value"] = r["value"], o["value"]
    except Exception:
        pass
    return out


_BILL_QTY_RATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:pcs?|pc|nos?|no|units?|sets?|kg|mtrs?)?\.?\s*"
                               r"(?:x|×|\*|@|to)\s*(\d+(?:\.\d+)?)\b", re.I)
_BILL_TOTAL_RE = re.compile(r"\b(?:grand\s+|net\s+|sub[\s-]?)?total\b\W{0,8}?(\d[\d,]*(?:\.\d+)?)", re.I)


def claim_bill_check(repo: Dict[str, Any], fields: Dict[str, Any]) -> Dict[str, Any]:
    """The claim bill's ARITHMETIC, kept apart from its verification: every written
    line amount, each line's own quantity x rate where it prints one, the written
    (sub)totals per page, the independently recalculated sums (exact decimals) and
    every difference. Nothing is replaced: a recalculation never stands in for a
    written figure, and arithmetic that agrees is not a verified source."""
    from decimal import Decimal, InvalidOperation
    from backend.rag.narrative_guard import passages_from_bundle

    def dec(x):
        try:
            return Decimal(re.sub(r"[^\d.]", "", str(x or "")) or "x")
        except InvalidOperation:
            return None
    lists = [c for c in repo_get_all(repo, "claimed_contents") if isinstance(c.get("value"), list)]
    best = max(lists, key=lambda c: len(c["value"]), default=None)
    if not best:
        return {}
    src = str(best.get("source") or "")
    pages = [(p, t) for d, p, t in passages_from_bundle(str(repo.get("_cache_bundle") or ""))
             if d == src]
    unverified = any(isinstance(u, dict) and u.get("source") == src
                     for u in _json_or(fields.get("_unverified_amounts")) or [])
    lines = []
    for i, r in enumerate(best["value"]):
        if not isinstance(r, dict):
            continue
        amt = dec(r.get("amount"))
        desc = re.sub(r"\s+", " ", str(r.get("description") or "")).strip()
        # the written figure on its page: whole rupees with any (zero) paise as printed
        ip, _, fp = (str(amt) if amt is not None else "").partition(".")
        fig = (r"(?<![\d.])%s%s(?![\d])" % (ip, (r"\.%s" % fp) if fp.strip("0") else r"(?:\.0+)?")) if ip else ""
        page = next((p for p, t in pages if fig and re.search(fig, re.sub(r"(?<=\d),(?=\d)", "", t or ""))),
                    None)
        row = {"line": i + 1, "description": desc, "written_amount": str(amt) if amt is not None else "",
               "page": page, "unreadable": amt is None}
        qm = _BILL_QTY_RATE_RE.search(desc)
        if qm and amt is not None:
            calc = Decimal(qm.group(1)) * Decimal(qm.group(2))
            row.update(quantity=qm.group(1), rate=qm.group(2), recalculated=str(calc),
                       line_consistent=calc == amt)
        lines.append(row)
    groups = []
    for p, t in pages:
        mine = [x for x in lines if x["page"] == p and x["written_amount"]]
        totals = [dec(m.group(1)) for m in _BILL_TOTAL_RE.finditer(re.sub(r"(?<=\d),(?=\d)", "", t or ""))]
        totals = [x for x in totals if x is not None]
        s = sum((Decimal(x["written_amount"]) for x in mine), Decimal(0))
        if mine or totals:
            groups.append({"page": p, "lines": [x["line"] for x in mine], "recalculated_sum": str(s),
                           "written_totals": [str(x) for x in totals],
                           "differences": [str(x - s) for x in totals if x != s]})
    stated = dec(next((c.get("value") for c in repo_get_all(repo, "claim_bill_amount")
                       if c.get("source") == src), ""))
    total_lines = sum((Decimal(x["written_amount"]) for x in lines if x["written_amount"]), Decimal(0))
    consistent = (all(not g["differences"] for g in groups)
                  and all(x.get("line_consistent", True) for x in lines)
                  and not any(x["unreadable"] for x in lines)
                  and (stated is None or stated == total_lines
                       or any(str(stated) in g["written_totals"] for g in groups if not g["differences"])))
    return {"document": src, "lines": lines, "groups": groups,
            "stated_claim_amount": str(stated) if stated is not None else "",
            "recalculated_all_lines": str(total_lines),
            "grand_total_written": len([g for g in groups if g["written_totals"]]) <= 1,
            "status": "ARITHMETIC_CONSISTENT" if consistent else "ARITHMETIC_DISCREPANCY",
            "source_reading": ("read only from a scanned page (OCR) - unverified" if unverified
                               else "as extracted"),
            "verified": False}


def _claim_bill_note(chk: Dict[str, Any]) -> str:
    """ONE ';'-free surveyor line for the claim bill's arithmetic (or '')."""
    if not chk or chk.get("status") != "ARITHMETIC_DISCREPANCY":
        return ""
    parts = []
    for g in chk.get("groups") or []:
        if g["differences"]:
            parts.append("page %s lines add to %s against a written total of %s" % (
                g["page"], g["recalculated_sum"], " / ".join(g["written_totals"])))
        elif not g["written_totals"]:
            parts.append("page %s lines add to %s (no written total located)" % (g["page"], g["recalculated_sum"]))
    bad = [str(x["line"]) for x in chk.get("lines") or [] if x.get("line_consistent") is False]
    if bad:
        parts.append("line(s) %s: quantity x rate differs from the written amount" % ", ".join(bad))
    if chk.get("stated_claim_amount") and chk["stated_claim_amount"] != chk.get("recalculated_all_lines"):
        parts.append("the stated claim figure %s differs from the sum of all lines %s" % (
            chk["stated_claim_amount"], chk["recalculated_all_lines"]))
    return ("CLAIM_BILL_ARITHMETIC: %s - %s - every written figure is kept as written and the "
            "source (%s) must be verified" % (chk.get("document"), ", ".join(parts) or "figures do not reconcile",
                                             chk.get("source_reading"))).replace(";", ",")


def _replace_notes(fields: Dict[str, Any], key: str, prefixes: Tuple[str, ...], new: List[str]) -> None:
    keep = [n.strip() for n in str(fields.get(key) or "").split(";")
            if n.strip() and not n.strip().startswith(prefixes)]
    val = "; ".join(dedupe_notes(keep + [n for n in new if n]))
    if val:
        fields[key] = val
    else:
        fields.pop(key, None)


_PERIL_NOTE = "FACT_CONFLICT: cause of loss (peril)"
_PLACE_NOTE = "FACT_CONFLICT: place of loss (incident site)"
_APPOINT_NOTE = "APPOINTMENT_DATE_DIFFERS:"


DOC_TYPE_REVIEW_TAG = "DOCUMENT_TYPE_REVIEW"


def doc_type_review_notes(repo: Dict[str, Any]) -> List[str]:
    """One surveyor note per document whose file name, content reading and stored type
    disagree. The type in use is named; a file name never decides it."""
    out = []
    for fn, r in sorted(((repo or {}).get("_doc_type_review") or {}).items()):
        if not isinstance(r, dict):
            continue
        parts = ["'%s' is treated as %s" % (fn, r.get("type") or "GENERAL")]
        if r.get("content") and r.get("content") != r.get("type"):
            parts.append("its content now reads as %s (it was extracted as %s - a re-extraction "
                         "re-types it)" % (r["content"], r.get("type")))
        if r.get("name_hint") and r.get("name_hint") != r.get("type"):
            parts.append("its file name suggests %s, which decides nothing" % r["name_hint"])
        out.append("%s: %s" % (DOC_TYPE_REVIEW_TAG, re.sub(r"[;\s]+", " ", ", ".join(parts))))
    return out


UNTRANSLATED_ROWS_KEY = "_untranslated_item_rows"   # claim-list rows left in another language


def untranslated_item_rows(repo: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{document, page, count, rows}] per claim document: the item rows recorded in another
    language that are NOT read as affected property -- their condition was never translated,
    so no damage linkage could be read. Never printed as affected items and never silently
    lost: the Fire ILA's report-language check names them for review."""
    from backend.rag.material_projection import relationships, row_text
    schedule, docs, out = _schedule_docs(repo), repo.get("documents") or {}, {}
    for source, row, _rel, reason in relationships(repo):
        # withheld BECAUSE untranslated (source_roles.property_evidence), never a row recorded
        # as intact, an inventory or a shortage in words that could be read
        if source in schedule or not str(reason).startswith("CONDITION_UNTRANSLATED"):
            continue
        d = out.setdefault(source, {"document": source, "count": 0, "rows": [], "page": str(
            ((docs.get(source) or {}).get("field_pages") or {}).get("item_quantities") or "")})
        d["count"] += 1
        if len(d["rows"]) < 6:
            d["rows"].append(row_text(row).replace(";", ","))
    return list(out.values())


ORDER_AMOUNTS_KEY = "_order_amounts"
_ORDER_NO_KEY_RE = re.compile(r"\b(?:p\.?\s*o\.?|purchase\s+order|work\s+order|w\.?\s*o\.?)\s*(?:no|number|#)", re.I)
_ORDER_TOTAL_KEY_RE = re.compile(r"^\s*(?:sub[\s-]*total|total(?:\s+amount)?|grand\s+total|net\s+amount|"
                                 r"taxable\s+(?:value|amount))\s*$", re.I)


def order_amounts(repo: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Each PURCHASE / WORK ORDER's own amounts as its key/value record prints them (its
    number, date and every total line, verbatim) -- an amount ROLE of its own: an order for
    parts is never the insured's formal claim, an estimate or an assessment. Read only."""
    out = []
    for fn, d in ((repo or {}).get("documents") or {}).items():
        kv = ((d or {}).get("fields") or {}).get("key_values")
        if not isinstance(kv, dict):
            continue
        no = next((str(v) for k, v in kv.items() if _ORDER_NO_KEY_RE.search(str(k)) and str(v).strip()), "")
        totals = [{"label": str(k), "amount": str(v)} for k, v in kv.items()
                  if _ORDER_TOTAL_KEY_RE.match(str(k)) and re.search(r"\d", str(v))]
        if no and totals:
            out.append({"document": fn, "order_no": no,
                        "date": str(kv.get("Date") or kv.get("date") or kv.get("PO Date") or ""),
                        "totals": totals})
    return out


ENTITY_PROSE_KEYS = ("fire_circumstances", "fire_nature_extent", "fire_observations", "fire_pp_cause",
                     "fire_semantic", "about_the_insured", "fire_construction", "fire_newspaper_police_report")
ENTITY_PLACE_KEYS = ("fire_loss_location", "fire_survey_location", "fire_repair_location", "location_of_loss")


def canonical_entities(repo: Dict[str, Any], fields: Dict[str, Any], prov: Dict[str, Any]) -> List[Dict[str, Any]]:
    """FIRE-1 real-document correction, in place, idempotent: an OCR misreading of the insured's /
    insurer's name (evidence_reconcile.entity_misreadings: one OCR-variant word against the
    canonical entity the stronger sources agree on) is replaced by the canonical word in the
    derived place fields and the MODEL-written prose -- only beside the rest of the entity's name.
    API / manual values are never touched; the reading as transcribed stays in provenance
    (`entity_reconciled`) and in one ENTITY_VARIANT_RECONCILED surveyor note per variant."""
    from backend.rag.evidence_reconcile import document_reliability
    from backend.rag.entity_reconcile import canonicalize_text
    rel = document_reliability(repo, case_record(fields, prov))
    recs: List[Dict[str, Any]] = []
    for doc, r in rel.items():
        for e in r.get("entity_misreadings") or []:
            if e not in recs:
                recs.append(dict(e, document=doc))
    changed = []
    for k in ENTITY_PLACE_KEYS + ENTITY_PROSE_KEYS:
        v = fields.get(k)
        if not isinstance(v, str) or not v.strip() or _is_protected(prov, k) or \
                str((prov.get(k) or {}).get("source") or "") in ("user", "user_saved", "authorized_override"):
            continue
        nv = v
        for e in recs:
            nv, ch = canonicalize_text(nv, [(e["misread"], e["canonical"])], e.get("context") or [])
            if ch:
                changed.append({"key": k, "document": e["document"], "read_as": e["misread"], "canonical": e["canonical"]})
        if nv != v:
            fields[k] = nv
            prov[k] = dict(prov.get(k) or {}, entity_reconciled=[c for c in changed if c["key"] == k])
    notes = [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
             if n.strip() and not n.strip().startswith("ENTITY_VARIANT_RECONCILED:")]
    for e in recs:
        notes.append("ENTITY_VARIANT_RECONCILED: %s reads the %s name as '%s' where the case record and the other "
                     "sources read '%s' - the canonical name is used, verify against the source"
                     % (e["document"], e.get("entity"), str(e.get("read_as") or "").replace(";", ","),
                        str(e.get("canonical_value") or "").replace(";", ",")))
    fields["_coverage_notes"] = "; ".join(dict.fromkeys(notes))
    return changed


def fire_read_evidence(repo: Dict[str, Any], fields: Dict[str, Any], prov: Dict[str, Any]) -> None:
    """The Fire ILA's read-time evidence, in place. Zero AI; idempotent (each value is
    recomputed and each note replaces its own earlier copy). The case record's (API)
    values are never changed: a documentary reading that differs is kept beside it
    and named to the surveyor as a reconciliation point."""
    from backend.rag.narrative_guard import _PERIL_CAUSE
    from backend.rag.loc_match import location_match
    steps = []
    from backend.rag.fire_coverage import verified_book_count
    count = verified_book_count(repo)
    stored_count = _json_or(fields.get("_fire_book_count"))
    stored_count = stored_count if isinstance(stored_count, dict) else {}
    if count:
        count["source_revision"] = str(fields.get("source_revision") or "")
        fields["_fire_book_count"] = json.dumps(count, ensure_ascii=False)
    elif "_page_kinds" in repo or stored_count.get("source_revision") != str(fields.get("source_revision") or ""):
        fields.pop("_fire_book_count", None)
    try:
        po = order_amounts(repo)
        if po:
            fields[ORDER_AMOUNTS_KEY] = json.dumps(po, ensure_ascii=False)
        else:
            fields.pop(ORDER_AMOUNTS_KEY, None)
    except Exception as e:                                   # evidence, never a blocker
        steps.append("order amounts: %s" % e)
    try:
        rows = _fire_source_item_rows(repo, fields, prov)
        if rows:
            fields[FIRE_ITEM_SOURCE_KEY] = json.dumps(rows, ensure_ascii=False)
        else:
            fields.pop(FIRE_ITEM_SOURCE_KEY, None)
    except Exception as e:                                   # evidence, never a blocker
        steps.append("items: %s" % e)
    try:
        # OUR survey site, recomputed from the stored repo (the rule fill_fire_fields
        # applies): a saved derived value read from another party's report never stands
        if (repo.get("documents") and not _is_protected(prov, "fire_survey_location")
                and str((prov.get("fire_survey_location") or {}).get("source") or "") in ("", "repo:multi", "multi")):
            _s = _fire_locations(repo, fields, _schedule_docs(repo), case_record(fields, prov))[1]
            if _s:
                fields["fire_survey_location"] = _s
            else:
                fields.pop("fire_survey_location", None)
    except Exception as e:                                   # evidence, never a blocker
        steps.append("survey site: %s" % e)
    try:
        canonical_entities(repo, fields, prov)
    except Exception as e:                                   # evidence, never a blocker
        steps.append("canonical entities: %s" % e)
    try:
        untranslated = untranslated_item_rows(repo)
        if untranslated:
            fields[UNTRANSLATED_ROWS_KEY] = json.dumps(untranslated, ensure_ascii=False)
        else:
            fields.pop(UNTRANSLATED_ROWS_KEY, None)
    except Exception as e:
        steps.append("untranslated rows: %s" % e)
    for key, fn in ((STATEMENT_DETECTED_KEY, statement_detection), (APPOINTMENT_KEY, appointment_evidence),
                    (INCIDENT_LOCATIONS_KEY, incident_locations)):
        try:
            v = fn(repo)
            if v:
                fields[key] = json.dumps(v, ensure_ascii=False)
            else:
                fields.pop(key, None)
        except Exception as e:
            steps.append("%s: %s" % (key, e))
    try:
        # who the survey records as met (meeting / inspection records), for the statement's
        # introduction and the preamble -- never the case record's loss contact
        att = survey_attendees(repo, fields, prov)
        if att:
            fields[ATTENDEES_KEY] = json.dumps(att, ensure_ascii=False)
            fields["_survey_attendees_text"] = attendees_text(att)
        else:
            fields.pop(ATTENDEES_KEY, None)
            fields.pop("_survey_attendees_text", None)
    except Exception as e:
        steps.append("attendees: %s" % e)
    notes_amount, notes_conf = [], []
    try:
        chk = claim_bill_check(repo, fields)
        if chk:
            fields[CLAIM_BILL_CHECK_KEY] = json.dumps(chk, ensure_ascii=False)
            notes_amount.append(_claim_bill_note(chk))
        else:
            fields.pop(CLAIM_BILL_CHECK_KEY, None)
    except Exception as e:
        steps.append("claim bill: %s" % e)
    api = lambda k: str((prov.get(k) or {}).get("source") or "") in ("website_api", "api")
    schedule = _schedule_docs(repo)
    # the PERIL the case record names vs the peril the claim documents record
    if api("cause_of_loss_brief"):
        rec = str(fields.get("cause_of_loss_brief") or "")
        rp = {p for p, rx in _PERIL_CAUSE.items() if rx.search(rec)}
        docs = [(str(c.get("source") or ""), str(c.get("value") or "").strip())
                for c in repo_get_all(repo, "cause_of_loss_short")
                if c.get("source") not in schedule and str(c.get("value") or "").strip()]
        dp = {p for _d, v in docs for p, rx in _PERIL_CAUSE.items() if rx.search(v)}
        if rp and dp and not rp & dp:
            notes_conf.append("%s - the case record (API) states '%s' while the claim documents record %s - "
                              "the case record's value is kept in its field and the peril requires "
                              "confirmation" % (_PERIL_NOTE, rec.strip(), ", ".join(
                                  "'%s' (%s)" % (v, d) for d, v in docs)))
    # the PLACE the case record gives vs where the claim documents place the incident
    if api("location_of_loss"):
        place = str(fields.get("location_of_loss") or "").strip()
        other = [r for r in _json_or(fields.get(INCIDENT_LOCATIONS_KEY)) or []
                 if isinstance(r, dict) and place and not location_match(place, r["value"])[0]]
        if other:
            notes_conf.append("%s - the case record (API) gives '%s' while %s - the case record's value "
                              "is kept in its field and the incident site requires confirmation"
                              % (_PLACE_NOTE, place, ", ".join("%s records '%s'" % (r["document"], r["value"])
                                                               for r in other)))
    # the case record's intimation date (its 'date of appointment' is the same API
    # value) vs the appointment mail's own date: two events, both kept
    _k = "date_of_intimation" if api("date_of_intimation") else (
        "date_of_appointment" if api("date_of_appointment") else "")
    mails = [r for r in _json_or(fields.get(APPOINTMENT_KEY)) or [] if isinstance(r, dict)]
    if _k:
        rec_d = parse_any_date(fields.get(_k))
        if rec_d and mails and rec_d not in {r["date"] for r in mails}:
            notes_conf.append("%s the appointment mail in %s is dated %s while the case record (API) gives "
                              "the intimation date as %s - two events, both kept, the preamble cites the "
                              "mail" % (_APPOINT_NOTE, mails[0]["document"], mails[0]["date"], rec_d))
    if len({r.get("date") for r in mails}) > 1:
        # several appointing mails, several dates: the earliest is cited, every one is named
        notes_conf.append("%s the appointing mails are dated %s - the preamble cites the earliest (the "
                          "original instruction), confirm it" % (_APPOINT_NOTE, ", ".join(
                              "%s (%s)" % (r.get("date"), r.get("document")) for r in mails)))
    _replace_notes(fields, "_amount_discrepancies", ("CLAIM_BILL_ARITHMETIC:",), notes_amount)
    _replace_notes(fields, "_fact_conflicts", (_PERIL_NOTE, _PLACE_NOTE, _APPOINT_NOTE), notes_conf)
    # a document whose file name, content reading and type disagree (doc_repo's
    # `_doc_type_review`): the file name is provenance, the content decides
    _replace_notes(fields, "_coverage_notes", (DOC_TYPE_REVIEW_TAG,), doc_type_review_notes(repo))
    if steps:
        _replace_notes(fields, "_coverage_notes", ("FIRE_READ_EVIDENCE_INCOMPLETE",),
                       ["FIRE_READ_EVIDENCE_INCOMPLETE: %s" % " / ".join(steps).replace(";", ",")])


def apply_fire_policy(repo: Dict[str, Any], ps: Dict[str, Any],
                      fields: Dict[str, str], prov: Dict[str, Any]) -> None:
    """The Fire ILA's report-facing policy data, decided ONCE. Mutates in place.

        sum insured : monetary (is_si_amount) AND si_decision APPLICABLE
                      -> fire_si_rows
        excess      : policy_decision APPLICABLE OR surveyor-selected
                      -> fire_excess_rows
        definitions : every property definition the policy prints
                      -> fire_property_definitions (evidence for Policy Purview)

    Everything not printed is kept as a candidate with its reason
    (_fire_candidates, surveyor-only) and counted in _policy_discrepancies.
    """
    import json as _json
    ps = ps or {}
    src = {"source": "repo:policy_structure"}
    from backend.rag.fire_coverage import SCHEDULE_KEY, schedule
    fields[SCHEDULE_KEY] = _json.dumps(schedule({"documents": {"policy_structure": {
        "fields": {"policy_structure": ps}}}}), ensure_ascii=False)
    prov[SCHEDULE_KEY] = dict(src)
    notes: List[str] = []
    cands: List[Dict[str, Any]] = []

    # THE common applicability engine (si_decision / policy_decision), the
    # same one Engineering uses: the loss's verdicts first, then the section
    # that responds, then the row. Fire's stricter relevance prompt (a row not
    # connected to the damaged property is false) is what keeps a Fire
    # schedule narrow; the decision rules themselves are not Fire-specific.
    _ctx = si_context(ps)
    selection: List[Dict[str, Any]] = []
    si, seen, si_held, si_unjudged = [], set(), 0, 0
    for r in ps.get("sum_insured_rows") or []:
        if not isinstance(r, dict):
            continue
        desc = re.sub(r"\s+", " ", str(r.get("description") or "")).strip()
        amt = str(r.get("amount") or "").strip()
        if (not desc or ((_si_level(r) <= 0 or str(r.get("value_kind") or "") == "section")
                         and (not is_si_amount(amt) or is_si_total(r)))):
            # A figure-less heading is structure, not cover. A SECTION line
            # carrying its own declared figure is that section's Sum Insured
            # and is decided like any other row (si_section_value).
            continue
        base = {"description": desc, "amount": amt,
                "section": str(r.get("section") or "").strip(),
                "source_file": str(r.get("source_file") or ""),
                "source_pages": str(r.get("source_pages") or "")}
        if not is_si_amount(amt):
            cands.append(dict(base, list="sum_insured",
                              reason="no monetary sum insured in the schedule"
                                     + (" (%s)" % amt if amt else "")))
            continue
        # Same label and figure under two SECTIONS are two covers, not a repeat.
        k = (_norm_name(r.get("section")), _norm_name(desc), _digits(amt))
        if k in seen:
            notes.append("FIRE_DUPLICATE_SI_ROW: '%s' repeated - kept once" % desc)
            continue
        seen.add(k)
        _dec, _reason = si_decision(r, _ctx)
        selection.append(dict(policy_selection_entry(r, "sum_insured", _dec, _reason),
                              printed=_dec == APPLICABLE))
        if _dec == APPLICABLE:
            si.append(dict(base, sl_no=str(r.get("sl_no") or "").strip(),
                           level=_si_level(r),
                           value_kind=str(r.get("value_kind") or "main_si"),
                           **({"value_type": r["value_type"]} if r.get("value_type") else {}),
                           relevance=_reason))
        else:
            si_held += 1
            si_unjudged += 0 if _judged(r) else 1
            cands.append(dict(base, list="sum_insured", reason=_reason))
    if si_held:
        notes.append("FIRE_SI_NOT_APPLICABLE: %d sum insured row(s) are not printed "
                     "because they were not judged applicable to this loss%s - each "
                     "is a candidate" % (si_held, (" (%d carried no verdict)" % si_unjudged)
                                         if si_unjudged else ""))

    ex, ex_seen, ex_held = [], set(), 0
    for r in ps.get("excess") or []:
        if not isinstance(r, dict):
            continue
        text = re.sub(r"\s+", " ", str(r.get("text") or "")).strip()
        ctype = re.sub(r"\s+", " ", str(r.get("claim_type") or "")).strip()
        if not text:
            continue
        k = _norm_name(ctype) + "|" + _norm_name(text)
        if k in ex_seen:
            continue
        ex_seen.add(k)
        base = {"claim_type": ctype, "text": text,
                "section": str(r.get("section") or "").strip(),
                "source_file": str(r.get("source_file") or ""),
                "source_pages": str(r.get("source_pages") or "")}
        _role = excess_misclassified(r)
        _dec, _reason = ((APPLICABLE, "selected by the surveyor") if r.get("selected") is True
                         else (NOT_APPLICABLE, "classified as %s wording, not an excess / "
                               "deductible" % _role) if _role
                         else policy_decision(r, _ctx["app"], _ctx["act"]))
        selection.append(dict(policy_selection_entry(r, "excess", _dec, _reason),
                              printed=_dec == APPLICABLE))
        if _dec == APPLICABLE:
            ex.append(dict(base, relevance=_reason))
        else:
            ex_held += 1
            cands.append(dict(base, list="excess", name=text, reason=_reason))
    notes.extend("FIRE_" + n for n in excess_conflicts(ex))
    if ex_held:
        notes.append("FIRE_EXCESS_NOT_APPLICABLE: %d excess provision(s) are not "
                     "printed because they were not judged applicable to this loss "
                     "- each is a candidate" % ex_held)

    defs = [{"name": re.sub(r"\s+", " ", str(r.get("name") or "")).strip(),
             "definition": re.sub(r"\s+", " ", str(r.get("definition") or "")).strip(),
             "source_file": str(r.get("source_file") or "")}
            for r in ps.get("property_definitions") or [] if isinstance(r, dict)]
    defs = [d for d in defs if d["name"] and d["definition"]]

    for key, val in (("fire_si_rows", si), ("fire_excess_rows", ex),
                     ("fire_property_definitions", defs), ("_fire_candidates", cands),
                     ("_policy_selection", selection)):
        if _is_protected(prov, key):
            continue
        if val:
            fields[key] = _json.dumps(val, ensure_ascii=False)
            prov[key] = dict(src)
        else:
            fields.pop(key, None)
            prov.pop(key, None)

    from backend.llm.router import FAILURE_TEXT as _FT
    from backend.rag.doc_repo import fire_policy_read_incomplete
    for _c in repo_get_all(repo, "policy_structure"):
        _iw = (_c.get("value") or {}).get("_incomplete_windows")
        if _iw:
            # WHY they were not read: a call the spending limit refused never reached the
            # provider, which is not a page that "returned no structure"
            _why = _FT.get(str((_c.get("value") or {}).get("_incomplete_reason") or ""), "")
            _again = fire_policy_read_incomplete((repo.get("documents") or {}).get(_c.get("source")) or {})
            notes.append("FIRE_POLICY_PAGES_NOT_READ: %s pages %s were not read (%s) - sum insured or "
                         "excess printed there are NOT in this report%s"
                         % (_c.get("source") or "policy", ", ".join(dict.fromkeys(map(str, _iw))),
                            _why or "the policy read returned no complete structure",
                            " - a Re-Extract reads them again" if _again else ""))
    # This writer owns the FIRE_ notes: replace its own, keep everyone else's.
    _prev = [p.strip() for p in str(fields.get("_policy_discrepancies") or "").split(";")
             if p.strip() and not p.strip().startswith("FIRE_")]
    if _prev or notes:
        fields["_policy_discrepancies"] = "; ".join(_prev + notes)
        prov["_policy_discrepancies"] = dict(src)
    else:
        fields.pop("_policy_discrepancies", None)
