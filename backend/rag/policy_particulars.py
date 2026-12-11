"""backend/rag/policy_particulars.py — the case's POLICY PARTICULARS, deterministic.

Zero AI, zero network. What the report states ABOUT each policy supplied with a case
(number, type, period, its own printed total Sum Insured, its schedule's item-wise
Sum Insured, the claim number it was registered under) — never which part of it
responds to the loss: that stays with the applicability engine (repo_fill
si_decision / policy_decision, or the Policy Intelligence Engine under v2).

  * TOTAL SUM INSURED is the policy's OWN printed total: the figure printed in
    words ("Total Sum Insured In Words : Rupees Twelve Crores Forty Lakhs Only")
    corroborated by the same figure printed in digits in the same document, else
    a grounded policy_si value of the native policy read. Never a sum of rows the
    applicability engine happened to select, never a claim-side figure.
  * ITEM-WISE SUM INSURED comes from the schedule's own table GEOMETRY on a
    digital page (the label and its amount share one printed row). A digital text
    layer often flattens such a table column by column ("label label ... amount
    amount ..."), so no quote can prove which amount belongs to which label — the
    native read rightly quarantines them. The rows are accepted only when their
    amounts add up EXACTLY to the grounded printed total; otherwise none is kept.
  * RELATED POLICIES: every other policy supplied with the case, or named with
    this loss in the claim correspondence, kept DISTINCT from the primary — its
    Sum Insured is never added to the primary's. A related cover that duplicates
    an item of the primary schedule is flagged as possible concurrent cover for
    the surveyor to confirm and allocate.
  * CLAIM NUMBERS are read where the correspondence pairs a "Claim Number" with a
    "Policy No." — so a case with two claims under two policies gets each claim
    under its own policy, never one for the other.

Nothing here knows a case, an insurer or a policy family: every rule reads what
the documents print.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

PARTICULARS_KEY = "policy_particulars"
VERSION = "pp1"

# ── Indian number words ────────────────────────────────────────────────────
_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split())}
_SCALES = {"thousand": 10 ** 3, "lakh": 10 ** 5, "lakhs": 10 ** 5, "lac": 10 ** 5,
           "lacs": 10 ** 5, "crore": 10 ** 7, "crores": 10 ** 7,
           "million": 10 ** 6, "billion": 10 ** 9}


def words_to_number(text: str) -> Optional[int]:
    """'Twelve Crores Forty Lakhs' -> 124000000; None when no number word is read.
    'Rupees', 'Indian', 'and', 'only' are skipped; any other word ends the number."""
    total = current = 0
    seen = False
    for w in re.findall(r"[a-z]+", str(text or "").lower()):
        if w in _UNITS:
            current += _UNITS[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w in _SCALES:
            total += (current or 1) * _SCALES[w]
            current = 0
        elif w in ("and", "rupees", "rupee", "indian", "rs", "inr", "only"):
            continue
        else:
            if seen:
                break
            continue
        seen = True
    return total + current if seen else None


# ── Money figures ──────────────────────────────────────────────────────────
_MONEY_TOKEN = re.compile(
    r"^(?:rs\.?|inr|₹)?\s*(\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d{4,})(?:\.\d{1,2})?(?:/-)?$",
    re.I)
_MONEY_IN_TEXT = re.compile(r"(?<![\d,./])(\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+)(?:\.\d{1,2})?(?![\d,])")


def money_value(token: str) -> Optional[int]:
    m = _MONEY_TOKEN.match(str(token or "").strip())
    if not m:
        return None
    try:
        return int(m.group(1).replace(",", ""))
    except ValueError:
        return None


def indian_grouping(n: int) -> str:
    s = str(int(n))
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def _flat(text: str) -> str:
    """Page text without table / HTML markup: a label and its value read as one run."""
    t = re.sub(r"\[/?TABLE\]", " ", str(text or ""))
    t = re.sub(r"<br\s*/?>", " ", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = t.replace("&amp;", "&").replace("|", " ")
    return re.sub(r"\s+", " ", t).strip()


def _norm_no(v: str) -> str:
    return re.sub(r"[\s.]+", "", str(v or "")).upper()


# ── The policy's own printed total ─────────────────────────────────────────
_TOTAL_WORDS_RE = re.compile(
    r"total\s+sum\s+insured\s+in\s+words\s*[:\-]?\s*((?:indian\s+)?rupees?\s+[a-z\s,\-]+?)\s+only",
    re.I)
# The schedule's own total label: "Total Sum Insured", or its printed short forms
# "Total SI" / "Total S.I." / "Total S. I." -- optionally with the currency in
# brackets ("Total Sum Insured (INR)"). A bare "SI" elsewhere, a claim amount, a
# limit, an estimate or a deductible is never this label.
_TOTAL_LABEL = (r"total\s+(?:sum\s+insured(?!\s+in\s+words)|s\.?\s?i\.?(?![a-z]))"
                r"\s*(?:\(\s*(?:rs\.?|inr|₹)\s*\))?")
_TOTAL_FIG_RE = re.compile(
    _TOTAL_LABEL + r"\s*[:\-|]?\s*(?:rs\.?|inr|₹)?\s*"
    r"(\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d{4,})(?:\.\d{1,2})?(?![\d,])", re.I)
_SHORT_TOTAL_RE = re.compile(r"total\s+s\.?\s?i\.?(?![a-z])", re.I)
# The short form is accepted only on a page that is a policy schedule: it names the
# sum insured or the schedule / policy in full somewhere.
_SCHEDULE_CONTEXT_RE = re.compile(r"sum\s+insured|schedule|policy", re.I)


def printed_total_si(pages: List[Tuple[int, str]]) -> Optional[Dict[str, Any]]:
    """The total Sum Insured a policy document prints about itself, or None.

    'Total Sum Insured In Words' read to a figure, kept only when the SAME figure
    is also printed in digits in the document (two independent prints agree); else
    an explicit total label ('Total Sum Insured', 'Total SI', 'Total S.I.', with or
    without '(INR)') followed by its figure. Callers pass a CONTRACT document's
    pages only (a claim document's 'total' is never a policy total)."""
    flat = [(p, _flat(t)) for p, t in pages]
    for p, t in flat:
        m = _TOTAL_WORDS_RE.search(t)
        n = words_to_number(m.group(1)) if m else None
        if not n or n < 1000:
            continue
        for q, u in flat:
            for f in _MONEY_IN_TEXT.finditer(u):
                if int(f.group(1).replace(",", "")) == n:
                    return {"amount": n, "figure": f.group(1), "page": q, "words_page": p,
                            "words": m.group(1).strip(), "method": "words+figure"}
    for p, t in flat:
        for m in _TOTAL_FIG_RE.finditer(t):
            if (_SHORT_TOTAL_RE.match(m.group(0))
                    and not _SCHEDULE_CONTEXT_RE.search(t[:m.start()] + t[m.end():])):
                continue
            v = int(m.group(1).replace(",", ""))
            if v < 1000:
                continue
            return {"amount": v, "figure": m.group(1), "page": p, "method": "labelled_total"}
    return None


def printed_totals_si(pages: List[Tuple[int, str]]) -> List[Dict[str, Any]]:
    """EVERY labelled 'Total Sum Insured' figure a contract document prints, one per
    distinct amount (first page kept). A schedule and its annexure can print totals of
    different scopes; printed_total_si keeps the first, this one lets a caller see that
    they disagree instead of choosing one."""
    out: Dict[int, Dict[str, Any]] = {}
    for p, t in ((p, _flat(t)) for p, t in pages):
        for m in _TOTAL_FIG_RE.finditer(t):
            if (_SHORT_TOTAL_RE.match(m.group(0))
                    and not _SCHEDULE_CONTEXT_RE.search(t[:m.start()] + t[m.end():])):
                continue
            v = int(m.group(1).replace(",", ""))
            if v >= 1000 and v not in out:
                out[v] = {"amount": v, "figure": indian_grouping(v), "page": p,
                          "basis": "‘Total Sum Insured’ printed on page %s" % p}
    return list(out.values())


# A schedule row that REFERS to an annexure / list for its breakdown carries a policy-level
# figure ("As per Annexure 'B'  100,000,000.00"): the annexure's rows are its components.
_REFERENCE_ROW_RE = re.compile(
    r"^\W*(?:as\s+per|refer(?:\s+to)?|vide|see)\s+(?:the\s+)?(?:attached\s+)?"
    r"(?:annexure|annex|schedule|list|enclosure|statement|appendix)\b", re.I)


def reference_si_rows(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Main Sum Insured rows of a policy read whose label refers to an annexure / list
    (a policy-level figure whose breakdown is printed elsewhere)."""
    ps = ((doc or {}).get("fields") or {}).get("policy_structure") or {}
    if isinstance(ps, str):
        try:
            ps = json.loads(ps)
        except Exception:
            ps = {}
    out = []
    for r in (ps.get("sum_insured_rows") or []) if isinstance(ps, dict) else []:
        if (isinstance(r, dict) and _REFERENCE_ROW_RE.match(str(r.get("description") or ""))
                and str(r.get("value_kind") or "main_si") == "main_si"):
            v = money_value(re.sub(r"(?i)^(?:rs\.?|inr|₹)\s*", "", str(r.get("amount") or "")))
            if v and v >= 1000:
                out.append({"amount": v, "figure": indian_grouping(v),
                            "basis": "policy schedule, ‘%s’" % str(r.get("description")).strip()})
    return out


# A LIMIT / liability line is never a schedule item, whatever its figure adds up to.
_LIMIT_ROW_RE = re.compile(r"covered\s+up\s*to|\bupto\b|%\s*of\s*(?:the\s+)?(?:s\.?\s?i\b|sum)|"
                           r"\blimit\b|liabilit|any\s+one\s+(?:accident|occurrence|event)|"
                           r"\baoa\b|\baoy\b|in\s+the\s+aggregate", re.I)


def native_total_si(read: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A verified policy_si value the native read printed as a policy/section TOTAL
    (one only; two different ones are not a total)."""
    vals = [v for v in ((read or {}).get("policy") or {}).get("values") or []
            if isinstance(v, dict) and v.get("value_concept") == "policy_si"
            and isinstance(v.get("amount"), (int, float)) and v.get("amount")
            and (v.get("origin") or {}).get("grounding") == "verified"
            and v.get("total_scope") in ("policy", "section")]
    amounts = {int(v["amount"]) for v in vals}
    if len(amounts) != 1:
        return None
    v = vals[0]
    return {"amount": int(v["amount"]), "figure": indian_grouping(int(v["amount"])),
            "page": (v.get("origin") or {}).get("page"), "method": "native_read"}


# ── Item-wise Sum Insured from the schedule table's geometry ───────────────
def schedule_item_rows(pdf_path: str, total: int,
                       pages: Optional[Iterable[int]] = None,
                       prefer_page: Optional[int] = None) -> Dict[str, Any]:
    """{'rows': [...], 'page': n} — the schedule's label/amount rows whose amounts add
    up EXACTLY to `total`, read from a digital page's word geometry. {} when the page
    is not digital, no column adds up, or more than one does (ambiguous).

    `prefer_page` is the page that prints the grounded total: rows found there are
    THE schedule (a proposal transcript repeating it elsewhere is not a second,
    competing schedule)."""
    if not (pdf_path and total and os.path.isfile(pdf_path)
            and pdf_path.lower().endswith(".pdf")):
        return {}
    try:
        import pdfplumber
    except ImportError:
        return {}
    found: List[Dict[str, Any]] = []
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for pi, page in enumerate(pdf.pages, start=1):
                if pages and pi not in set(pages):
                    continue
                rows = _rows_on_page(page.extract_words() or [], total)
                if rows:
                    found.append({"page": pi, "rows": rows})
    except Exception:
        return {}
    pref = [f for f in found if prefer_page and f["page"] == prefer_page]
    if pref:
        return pref[0]
    return found[0] if len(found) == 1 else {}


# Any printed figure (a "0.00" row included) starts a new row, never a wrapped label.
_FIGURE_WORD_RE = re.compile(r"^(?:rs\.?|inr|₹)?\d[\d,]*(?:\.\d{1,2})?(?:/-)?$", re.I)
_SI_ONLY_LABEL_RE = re.compile(r"^\s*(?:total\s*)?(?:sum\s*insured|s\.?\s?i\.?)\s*"
                               r"(?:\(\s*(?:rs\.?|inr|₹)\s*\))?\s*[:\-|]?\s*(?:rs\.?|inr|₹)?\s*$",
                               re.I)
# 'Total', 'Grand Total', and a text layer that prints no spaces ('TotalSumInsured',
# 'TOTALSUMINSURED'): a glued label is still the total row, never an insured item
_TOTAL_ROW_RE = re.compile(r"^\s*(?:grand\s*|sub[\s-]*)?total(?:\b|(?=\s*(?:sum|s\.?\s?i\b|insured|value|amount)))",
                           re.I)


def _unglue(label: str) -> str:
    """'TotalSumInsured' -> 'Total Sum Insured' (a text layer that drops the spaces)."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(label or ""))


def _rows_on_page(words: List[Dict[str, Any]], total: int) -> List[Dict[str, Any]]:
    """The item rows of ONE schedule table whose amounts add up to `total`.

    ANCHORED first: a column's own total row (a line whose label starts 'Total' and
    whose figure is `total`) closes the table -- the item rows are the money rows
    directly above it that add up to it, ONE row included (a schedule may insure a
    single interest). Rows below the total (add-on covers, premium) are never
    items. With no total row printed, a run of >= 2 rows that adds up is accepted
    as before, and a single row only when it is the ONLY row anywhere on the page
    carrying exactly that figure. Anything ambiguous returns []."""
    lines: List[List[Dict[str, Any]]] = []
    for w in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= 2.0:
            lines[-1].append(w)
        else:
            lines.append([w])
    money = [(li, w, money_value(w["text"])) for li, ln in enumerate(lines) for w in ln]
    money = [(li, w, v) for li, w, v in money if v and v >= 1000]

    def label_of(li, mw):
        return _unglue(" ".join(w["text"] for w in lines[li] if w["x1"] < mw["x0"] - 4))

    def is_total(t):
        # 'Total ...', and a row labelled only 'Sum Insured' / 'SI' (the policy's
        # summary line), state the TOTAL -- never an insured item.
        lab = label_of(t[0], t[1])
        return bool(_TOTAL_ROW_RE.match(lab) or _SI_ONLY_LABEL_RE.match(lab))

    cols: List[List[Tuple[int, Dict[str, Any], int]]] = []
    for item in sorted(money, key=lambda t: t[1]["x1"]):
        if cols and abs(cols[-1][-1][1]["x1"] - item[1]["x1"]) <= 4.0:
            cols[-1].append(item)
        else:
            cols.append([item])
    anchored, loose = [], []
    for col in cols:
        col = sorted(col, key=lambda t: t[0])
        if len({li for li, _, _ in col}) != len(col):
            continue                                 # two figures on one line: not a column
        for k, t in enumerate(col):                  # a printed total closes its table
            if t[2] != total or not is_total(t):
                continue
            s, i = 0, k
            while i > 0 and s < total:
                i -= 1
                if is_total(col[i]):
                    break
                s += col[i][2]
            if s == total and i < k:
                anchored.append(col[i:k])
        items = [t for t in col if not is_total(t)]
        for i in range(len(items)):                  # contiguous runs only
            s = 0
            for j in range(i, len(items)):
                s += items[j][2]
                if s == total and j > i:
                    loose.append(items[i:j + 1])
                if s >= total:
                    break
    hits = {tuple(id(t[1]) for t in h): h for h in anchored}
    if not hits:
        hits = {tuple(id(t[1]) for t in h): h for h in loose}
    if not hits:
        single = [t for t in money if t[2] == total and not is_total(t)]
        if len(single) == 1:
            hits = {(id(single[0][1]),): [single[0]]}
    if len(hits) != 1:
        return []
    hits = list(hits.values())
    run = hits[0]
    gaps = [lines[b][0]["top"] - lines[a][0]["top"]
            for a, b in zip(range(len(lines) - 1), range(1, len(lines)))]
    pitch = sorted(gaps)[len(gaps) // 2] if gaps else 10.0
    row_lines = {li for li, _, _ in run}
    out = []
    for k, (li, mw, v) in enumerate(run):
        label_words = [w for w in lines[li] if w["x1"] < mw["x0"] - 4]
        if not label_words:
            return []
        x_lab = min(w["x0"] for w in label_words)
        text = [" ".join(w["text"] for w in label_words)]
        nxt = run[k + 1][0] if k + 1 < len(run) else len(lines)
        prev_top = lines[li][0]["top"]
        for lj in range(li + 1, nxt):
            if lj in row_lines:
                break
            lw = [w for w in lines[lj] if w["x1"] < mw["x0"] - 4]
            if (not lw or abs(min(w["x0"] for w in lw) - x_lab) > 3.0
                    or lines[lj][0]["top"] - prev_top > 1.8 * pitch
                    or any(_FIGURE_WORD_RE.match(w["text"]) for w in lines[lj])):
                break
            text.append(" ".join(w["text"] for w in lw))
            prev_top = lines[lj][0]["top"]
        desc = re.sub(r"\s+", " ", _unglue(" ".join(text))).strip().rstrip(",;")
        desc = re.sub(r",(?=\S)", ", ", desc)
        if _TOTAL_ROW_RE.match(desc) or _SI_ONLY_LABEL_RE.match(desc):
            return []
        out.append({"description": desc, "amount": mw["text"].rstrip("/-"), "value": v})
    return out


# ── Claim numbers, paired with the policy they were registered under ───────
_CLAIM_RE = re.compile(r"claim\s*(?:number|no\.?)\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]{5,40})", re.I)
_POLICY_RE = re.compile(r"policy\s*(?:number|no\.?)\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]{5,40})", re.I)
_SI_IN_BLOCK = re.compile(r"sum\s+insured\s*[:\-]?\s*((?:rs\.?|inr|₹)\s*[\d,]+(?:\.\d+)?(?:/-)?)", re.I)
_EST_IN_BLOCK = re.compile(r"estimated\s+loss\s*[:\-]?\s*((?:above|approx\.?|around|about)?\s*"
                           r"(?:rs\.?|inr|₹)\s*[\d,.]+\s*(?:crores?|lakhs?|lacs?)?(?:/-)?)", re.I)
_TYPE_BEFORE = re.compile(r"(?:^|\s)\d{1,2}\s*[-.)]\s*([A-Z][A-Za-z &]{2,60}?)\s*$")


def _digits(v: str) -> int:
    return len(re.findall(r"\d", v or ""))


def claim_references(docs_pages: Dict[str, List[Tuple[int, str]]]) -> List[Dict[str, Any]]:
    """[{'claim_no', 'policy_no', 'policy_type', 'sum_insured', 'estimated_loss',
    'documents'}] — each claim number with the policy number printed in ITS block
    (from the claim label to the next claim label). A claim number with no policy
    number in its block is kept with policy_no ''."""
    refs: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for doc, pages in (docs_pages or {}).items():
        t = " ".join(_flat(tx) for _, tx in sorted(pages, key=lambda p: p[0]))
        ms = [m for m in _CLAIM_RE.finditer(t) if _digits(m.group(1)) >= 6]
        for i, m in enumerate(ms):
            end = ms[i + 1].start() if i + 1 < len(ms) else min(len(t), m.end() + 700)
            block = t[m.end():end]
            claim = m.group(1).rstrip("/-.")
            pm = next((p for p in _POLICY_RE.finditer(block) if _digits(p.group(1)) >= 6), None)
            pol = pm.group(1).rstrip("/-.") if pm else ""
            if _norm_no(pol) == _norm_no(claim):
                pol = ""
            tb = _TYPE_BEFORE.search(t[max(0, m.start() - 80):m.start()])
            si = _SI_IN_BLOCK.search(block) if pol else None
            est = _EST_IN_BLOCK.search(block) if pol else None
            key = (_norm_no(claim), _norm_no(pol))
            r = refs.setdefault(key, {"claim_no": claim, "policy_no": pol, "policy_type": "",
                                      "sum_insured": "", "estimated_loss": "",
                                      "documents": []})
            if tb and not r["policy_type"]:
                r["policy_type"] = tb.group(1).strip()
            if si and not r["sum_insured"]:
                r["sum_insured"] = si.group(1).strip()
            if est and not r["estimated_loss"]:
                r["estimated_loss"] = re.sub(r"\s+", " ", est.group(1)).strip()
            if doc not in r["documents"]:
                r["documents"].append(doc)
    paired = {k[0] for k in refs if k[1]}
    return [r for k, r in refs.items() if k[1] or k[0] not in paired]


def claim_for_policy(refs: List[Dict[str, Any]], policy_no: str,
                     n_policies: int = 1) -> Tuple[str, str]:
    """(claim number, reason). The one claim the correspondence pairs with this policy;
    with ONE policy in the case, the one claim number the documents carry. '' when
    none, or when two different claim numbers compete (a conflict, never resolved)."""
    pn = _norm_no(policy_no)
    paired = sorted({r["claim_no"] for r in refs if pn and _norm_no(r["policy_no"]) == pn})
    if len(paired) == 1:
        return paired[0], "paired with the policy number in the claim correspondence"
    if len(paired) > 1:
        return "", "CLAIM_NO_CONFLICT: " + " / ".join(paired)
    loose = sorted({r["claim_no"] for r in refs if not r["policy_no"]})
    if n_policies <= 1 and len(loose) == 1 and not any(r["policy_no"] for r in refs):
        return loose[0], "the only claim number in the documents (one policy in the case)"
    return "", ""


CLAIM_RESOLVED, CLAIM_CONFLICT, CLAIM_MISSING = "resolved", "conflict", "missing"
# Fire ILA (API display precedence): the case record's claim number is displayed while a
# document states another for this policy -- the disagreement is named, never resolved
CLAIM_API_DISPLAYED = "api_displayed"
CLAIM_CONFLICT_TAG = "CLAIM_NO_CONFLICT"


def claim_resolution(refs: List[Dict[str, Any]], primary_policy: str, api_claim: str = "",
                     api_policy: str = "", n_policies: int = 1,
                     api_first: bool = False) -> Dict[str, Any]:
    """THE claim number for the PRIMARY policy, by relationship -- never the first,
    last, latest, largest or a model's preference:
      1. the one claim number the correspondence pairs with the primary policy;
      2. the case record's claim number, tied to the primary policy by its own
         policy number;
      3. one policy in the case and exactly one claim number paired with none;
      4. otherwise CLAIM_NO_CONFLICT (the surveyor selects) -- including a
         correspondence pairing that disagrees with the case record.
    A claim paired with ANOTHER policy belongs to that policy and is never borrowed.
    `api_first` (the Fire ILA's API display precedence): a present case-record claim
    number IS the displayed value; a document pairing another number with this policy (or
    an unpaired one) makes it CLAIM_API_DISPLAYED with the CLAIM_NO_CONFLICT basis naming
    every number -- never a blank, never a document's number in its place.
    {'claim_no', 'status', 'basis', 'candidates': [{claim_no, policy_no, source,
    relationship, reason}]}. Pure."""
    pn = _norm_no(primary_policy)
    cands: List[Dict[str, Any]] = []
    seen = set()
    for r in refs or []:
        pol = str(r.get("policy_no") or "")
        rel = "primary" if pn and _norm_no(pol) == pn else ("related" if pol else "unpaired")
        key = (_norm_no(r.get("claim_no")), rel, _norm_no(pol))
        if key in seen:
            continue                                    # a duplicate reference
        seen.add(key)
        cands.append({"claim_no": str(r.get("claim_no") or ""), "policy_no": pol,
                      "source": ", ".join(r.get("documents") or []), "relationship": rel,
                      "reason": ("paired with policy %s in the claim correspondence" % pol) if pol
                      else "printed with no policy number"})
    api_rel = ""
    if str(api_claim or "").strip():
        api_rel = ("primary" if pn and _norm_no(api_policy) == pn else
                   "related" if api_policy and pn else "unpaired")
        cands.append({"claim_no": str(api_claim).strip(), "policy_no": str(api_policy or ""),
                      "source": "case record", "relationship": api_rel,
                      "reason": "the case record's claim number"
                      + (" for policy %s" % api_policy if api_policy else "")})

    def distinct(rows):
        return sorted({_norm_no(c["claim_no"]): c["claim_no"] for c in rows}.items())

    paired = distinct(c for c in cands if c["relationship"] == "primary" and c["source"] != "case record")
    api_tied = [c for c in cands if c["source"] == "case record" and c["relationship"] == "primary"]
    out = {"claim_no": "", "status": CLAIM_MISSING, "basis": "", "candidates": cands}
    if api_first and str(api_claim or "").strip():
        api_c = str(api_claim).strip()
        other = [c for c in cands if c["source"] != "case record" and c["relationship"] != "related"
                 and _norm_no(c["claim_no"]) != _norm_no(api_c)]
        out.update(claim_no=api_c, status=CLAIM_API_DISPLAYED if other else CLAIM_RESOLVED,
                   basis=("%s: %s - the case record's claim number is displayed, the documents' "
                          "reading requires confirmation" % (CLAIM_CONFLICT_TAG, " / ".join(
                              c["claim_no"] + " (" + c["source"] + ")" for c in cands
                              if c["relationship"] != "related")))
                   if other else "the case record's claim number")
        return out
    if len(paired) == 1 and not (api_tied and _norm_no(api_tied[0]["claim_no"]) != paired[0][0]):
        out.update(claim_no=paired[0][1], status=CLAIM_RESOLVED,
                   basis="paired with the policy number in the claim correspondence")
    elif paired:
        out.update(status=CLAIM_CONFLICT, basis="%s: %s" % (CLAIM_CONFLICT_TAG, " / ".join(
            c["claim_no"] + " (" + c["source"] + ")" for c in cands if c["relationship"] == "primary")))
    elif api_tied:
        out.update(claim_no=api_tied[0]["claim_no"], status=CLAIM_RESOLVED,
                   basis="the case record's claim number for this policy")
    else:
        loose = distinct(c for c in cands if c["relationship"] == "unpaired")
        related = any(c["relationship"] == "related" for c in cands)
        if n_policies <= 1 and not related and len(loose) == 1:
            out.update(claim_no=loose[0][1], status=CLAIM_RESOLVED,
                       basis="the only claim number in the documents (one policy in the case)")
        elif loose:
            out.update(status=CLAIM_CONFLICT, basis="%s: %s" % (CLAIM_CONFLICT_TAG, " / ".join(
                c["claim_no"] + " (" + c["source"] + ")" for c in cands
                if c["relationship"] == "unpaired")))
    return out


# ── Policy documents and the primary / related split ───────────────────────
_SCHEDULE_TITLE_RE = re.compile(
    r"\b((?:[A-Z][A-Z&']+\s+){0,7}?(?:[A-Z][A-Z&']+\s+)?(?:POLICY|INSURANCE(?:\s+POLICY)?))"
    r"\s+(?:POLICY\s+)?SCHEDULE\b")
_GENERIC = {"the", "of", "and", "insurance", "policy", "schedule", "cover", "covers",
            "incl", "including", "etc", "a", "an", "for", "to", "in", "on", "all", "risk",
            "risks", "sum", "insured", "item", "items", "section"}


def _tokens(s: str) -> set:
    out = set()
    for w in re.findall(r"[a-z0-9]+", str(s or "").lower()):
        if w in _GENERIC or len(w) < 2:
            continue
        out.add(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


def schedule_title(pages: List[Tuple[int, str]]) -> str:
    """The product title the contract prints on its SCHEDULE ('X POLICY SCHEDULE'),
    from the first page that prints one -- a proposal transcript or a cover letter
    in front of the schedule does not hide it."""
    for _, t in sorted(pages, key=lambda p: p[0]):
        for m in _SCHEDULE_TITLE_RE.finditer(_flat(t)):
            title = re.sub(r"\s+", " ", m.group(1)).strip()
            # 'POLICY SCHEDULE' alone names no product: never 'Policy' as a type
            if _type_tokens(title):
                return title
    return ""


# A financial institution the policy itself names (hypothecation / financier
# table), and whether the Agreed Bank Clause is attached. Read from the CONTRACT
# only; the name ends where the next printed field or clause begins.
_FINANCIER_RE = re.compile(
    r"(?i:financ\w*\s+institut\w*\s*(?:name)?)\s*(?:\d{1,2}\s+)?"
    r"([A-Z][A-Z0-9&.,'/\- ]{2,80}?)(?=\s+(?:\d{1,2}\.\s|[A-Z][a-z]|\[|$))")
_ACCOUNT_RE = re.compile(r"\s+A/?C\b.*$|\s+(?:ACCOUNT|LOAN)\s+NO\b.*$", re.I)
_BANK_CLAUSE_RE = re.compile(r"agreed\s+bank\s+clause", re.I)


# 'Bank Hypothecation Details:- 1. ICICI Bank Limited, Address- ... 2. RBL Bank Limited, ...'
_HYPOTHECATION_RE = re.compile(r"hypothecat\w*\s*(?:details?)?\s*[:\-]*\s*(.{0,900})", re.I)
_HYPO_ENTRY_RE = re.compile(r"(?:^|\s|\.)\d{1,2}\s*[.)]\s*([A-Z][A-Za-z0-9&.'\- ]{2,70}?"
                            r"(?:bank|financ\w*)[A-Za-z.' ]{0,25}?)\s*(?:,|address\b|-)", re.I)


def financiers(pages: List[Tuple[int, str]]) -> List[str]:
    """Financial institutions the policy names (account numbers dropped): a financier
    table, or a numbered bank hypothecation list."""
    out: List[str] = []
    for _, t in sorted(pages, key=lambda p: p[0]):
        ft = _flat(t)
        names = [_ACCOUNT_RE.sub("", m.group(1)).strip(" ,.-/") for m in _FINANCIER_RE.finditer(ft)]
        for h in _HYPOTHECATION_RE.finditer(ft):
            names += [re.sub(r"\s+", " ", m.group(1)).strip(" ,.-/") for m in _HYPO_ENTRY_RE.finditer(h.group(1))]
        for nm in names:
            if len(nm) >= 3 and nm.lower() not in {x.lower() for x in out}:
                out.append(nm)
    return out


# ── What the SCHEDULE itself says about its scope (deterministic, as printed) ──
# The standard policy WORDING is not the schedule: its general exclusions and
# conditions apply to every policy of the product and are never read here.
_WORDING_PAGE_RE = re.compile(r"in\s+consideration\s+of\s+the\s+insured|\bgeneral\s+exclusions\b|"
                              r"\bgeneral\s+conditions\b|grievance\s+redressal|insurance\s+ombudsman", re.I)
# a class of property the schedule removes from cover: 'Warranted that T&D lines are
# not covered under this policy', 'Basement stock is excluded'
_SCOPE_OUT_RE = re.compile(r"^\s*(?:(?:it\s+is\s+)?warr\w*\s+that\s+)?(?P<x>[^,;:]{2,60}?)\s+"
                           r"(?:is|are)\s+(?:not\s+covered|excluded)\b(?P<rest>[^,;]*)", re.I)
_LOC_COUNT_RE = re.compile(r"(?:total\s+)?(\d{1,4})\s*(?:no\.?\s*(?:of\s*)?)?(?:risk\s+)?locations?\b", re.I)
_AREA_CLAUSE_RE = re.compile(r"(?:\bthe\s+)?\b(?:entire|whole)\b[^.;]{0,80}?\b(?:area|city|district|jurisdiction|town)\b"
                             r"[^.;]{0,160}?\bcover\w*[^.;]*", re.I)
# a sentence ends at '.' / ';' before a capital -- never after the abbreviation 'No.'
_SENTENCE_RE = re.compile(r"(?<!\bNo)(?<!\bno)(?<!\bNO)[.;]\s+(?=[A-Z])")
_COINS_RE = re.compile(r"co[\s-]*insurance\s*(?:details?|share)?\s*[:\-]?\s*(.{0,400})", re.I)
_COINS_SHARE_RE = re.compile(r"([A-Za-z][A-Za-z0-9&.,'()\- ]{1,120}?)\s*[:\-]\s*(\d{1,3}(?:\.\d+)?)\s*%")


def _schedule_page_texts(pages: List[Tuple[int, str]]) -> List[Tuple[int, str]]:
    """The schedule's pages: every page before the standard wording begins, and a later
    page that heads itself as a schedule / annexure. The wording runs on from its first
    page (its continuation pages carry no heading of their own)."""
    out, wording = [], False
    for p, t in sorted(pages, key=lambda x: x[0]):
        ft = _flat(t)
        wording = wording or bool(_WORDING_PAGE_RE.search(ft))
        if not wording or re.search(r"\b(?:schedule|annexure)\b", ft[:200], re.I):
            out.append((p, ft))
    return out


def _clauses(text: str) -> List[str]:
    """Schedule cells split into their own clauses (',' ';' '.' and 'Warranties-' /
    'Clauses -' list heads), an ampersand kept ('T&D')."""
    t = re.sub(r"\b(?:warranties|clauses|exclusions|conditions)\s*[-:]\s*", ". ", text, flags=re.I)
    return [c.strip() for c in re.split(r"[.;,](?=\s|$)", t) if c.strip()]


def scope_restrictions(pages: List[Tuple[int, str]]) -> List[Dict[str, Any]]:
    """Classes of property the SCHEDULE says are not covered, verbatim, with page:
    [{'subject', 'text', 'page'}]. A statement of the policy, never a decision that it
    applies to a loss."""
    out: List[Dict[str, Any]] = []
    for p, t in _schedule_page_texts(pages):
        for c in _clauses(t):
            m = _SCOPE_OUT_RE.match(c)
            if not m:
                continue
            subj = re.sub(r"\s+", " ", m.group("x")).strip(" -")
            if len(subj.split()) > 7 or re.search(r"\b(?:loss|claim|damage|premium|policy)\b", subj, re.I):
                continue
            text = re.sub(r"\s+", " ", c).strip()
            text = re.sub(r"^\s*warr\w*\s+that", "Warranted that", text, flags=re.I)
            if not any(o["subject"].lower() == subj.lower() for o in out):
                out.append({"subject": subj, "text": text, "page": p})
    return out


def location_scope(pages: List[Tuple[int, str]]) -> Dict[str, Any]:
    """What the schedule prints about WHERE it covers: a number of locations (and an
    annexure for their details) and an area clause, verbatim. {} when it prints neither."""
    out: Dict[str, Any] = {}
    for p, t in _schedule_page_texts(pages):
        for c in _SENTENCE_RE.split(t):
            if "count" not in out and re.search(r"\blocations?\b", c, re.I) and re.search(
                    r"risk\s+location|locations?\s+covered|annexure", c, re.I):
                m = _LOC_COUNT_RE.search(c)
                if m and int(m.group(1)) >= 2:
                    seg = re.split(r"(?<=annexure)", c, maxsplit=1, flags=re.I)[0]
                    seg = re.sub(r"^.*?(?=risk\s+location|total\s+\d)", "", seg, flags=re.I | re.S).strip()
                    out.update(count=int(m.group(1)), text=seg.rstrip(" .") + ".", page=p,
                               annexure=bool(re.search(r"annexure", c, re.I)))
            if "area_clause" not in out:
                m = _AREA_CLAUSE_RE.search(c)
                if m:
                    out["area_clause"] = re.sub(r"\s+", " ", m.group(0)).strip(" .-") + "."
                    out.setdefault("page", p)
    return out


def coinsurance(pages: List[Tuple[int, str]], insurer: str = "") -> List[Dict[str, Any]]:
    """The co-insurance shares the schedule prints: [{'insurer', 'share'}]; 'Own Share'
    is the issuing insurer. [] unless at least two shares are printed."""
    for p, t in _schedule_page_texts(pages):
        m = _COINS_RE.search(t)
        if not m:
            continue
        seg = re.split(r"\b(?:policy\s+status|invoice\s+no|email\s+id|gstin|premium|sum\s+insured)\b",
                       m.group(1), maxsplit=1, flags=re.I)[0]
        rows = []
        for part in re.split(r"\s*&\s*|\s*;\s*|\s+and\s+(?=[A-Z])", seg):
            sm = _COINS_SHARE_RE.search(part)
            if not sm:
                continue
            name = re.sub(r"^\s*\d+\s+", "", sm.group(1)).strip(" .,-")
            name = re.sub(r"(?<=\w)-\s+(?=[a-z])", "", name)               # 'In- surance'
            # 'X Company Limited.-Delhi Branch' -> 'X Company Limited (Delhi Branch)'
            name = re.sub(r"^(.*?\b(?:limited|ltd))\.?\s*-\s*(\S.*)$", r"\1 (\2)", name, flags=re.I)
            own = bool(re.match(r"^own\s+share$", name, re.I))
            rows.append({"insurer": (str(insurer).split("\n")[0].strip() or "Own share") if own else name,
                         "share": sm.group(2) + "%", "own_share": own, "page": p})
        if len(rows) >= 2:
            return rows
    return []


_TYPE_GENERIC = {"policy", "insurance", "the", "of", "and", "cover", "schedule", "plan"}
# Standard Indian product abbreviations a case record uses for the product's own name
# (display only: the case record's value is kept as it is; the expansion is the SAME product).
PRODUCT_ABBREVIATIONS = {
    "SFSP": "Standard Fire and Special Perils Policy",
    "BLUS": "Bharat Laghu Udyam Suraksha Policy",
    "BSUS": "Bharat Sookshma Udyam Suraksha Policy",
    "BGRP": "Bharat Griha Raksha Policy",
    "IAR": "Industrial All Risks Policy",
    "EAR": "Erection All Risks Policy",
    "CAR": "Contractor's All Risks Policy",
    "MBD": "Machinery Breakdown Policy",
    "FLOP": "Fire Loss of Profit Policy",
    "MLOP": "Machinery Loss of Profit Policy",
    "EEI": "Electronic Equipment Insurance Policy",
    "CPM": "Contractor's Plant and Machinery Policy",
}


def expand_product(v: Any) -> str:
    """'SFSP' / 'SFSP Policy' / 'Sfsp' -> 'Standard Fire and Special Perils Policy'; any
    other value unchanged."""
    t = re.sub(r"\s+", " ", str(v or "")).strip()
    key = re.sub(r"(?i)\s*(?:insurance\s+)?polic(?:y|ies)\s*$", "", t).strip().upper()
    return PRODUCT_ABBREVIATIONS.get(key, t)


def _type_tokens(v: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", expand_product(v).lower())
            if w not in _TYPE_GENERIC and len(w) > 1}


def policy_type_conflict(api_value: str, document_value: str) -> bool:
    """True when the case record (API) and the contract document name DIFFERENT
    products: neither title's distinctive words contain the other's. Formatting,
    case and the words 'policy' / 'insurance' never make a conflict."""
    a, d = _type_tokens(api_value), _type_tokens(document_value)
    return bool(a and d and not (a <= d or d <= a))


_API_SOURCES = ("website_api", "api")
_PLACEHOLDERS: Optional[set] = None


def api_placeholder(v: Any) -> bool:
    """A case-record value that carries no information ('Other', 'NA', 'Unknown', blank)
    -- the same list and comparison as the policy engine's (policy_v1_conversion.json),
    read as reference data so this module imports no engine code."""
    global _PLACEHOLDERS
    if _PLACEHOLDERS is None:
        with open(os.path.join(os.path.dirname(__file__), "..", "data", "policy_v1_conversion.json"),
                  encoding="utf-8") as fh:
            _PLACEHOLDERS = set(json.load(fh)["api_placeholders"]["values"])
    t = re.sub(r"[^a-z/ ]+", " ", str(v if v is not None else "").lower()).strip()
    return re.sub(r"\s+policy$", "", re.sub(r"\s+", " ", t)).strip() in _PLACEHOLDERS


def type_conflict_note(fields: Dict[str, Any], prov: Dict[str, Any],
                       pp: Dict[str, Any], api_display: bool = False) -> str:
    """'POLICY_TYPE_CONFLICT: ...' (one '; '-free surveyor note) when the case
    record names a different product from the one the contract prints; ''
    otherwise. Both values and the document are stated; requires confirmation.
    `api_display` (Fire ILA): the case record's product is the displayed one."""
    prim = (pp or {}).get("primary") or {}
    doc_v = str(prim.get("policy_type") or "").strip()
    api_v = str((fields or {}).get("type_of_policy") or "").strip()
    src = str(((prov or {}).get("type_of_policy") or {}).get("source") or "")
    if not (doc_v and api_v and src in _API_SOURCES and policy_type_conflict(api_v, doc_v)):
        return ""
    return ("POLICY_TYPE_CONFLICT: case record (API) '%s' / policy document '%s' (%s) - "
            "%s, requires confirmation" % (
                api_v, doc_v, prim.get("source_document") or "policy",
                "the case record's product is displayed" if api_display else
                "the policy document's printed product is used for the policy particulars"))


def report_policy_type(fields: Dict[str, Any], pp: Dict[str, Any],
                       prov: Optional[Dict[str, Any]] = None, api_first: bool = False) -> str:
    """The policy type the report's POLICY particulars print: the contract's own
    printed product when the case carries the contract, else the case record.
    `api_first` (the Fire ILA's API display precedence): a case-record (API) product that
    is not a placeholder ('Other', 'NA' ...) is displayed; the contract's product stays in
    the particulars and a difference is POLICY_TYPE_CONFLICT."""
    api_v = str((fields or {}).get("type_of_policy") or "").strip()
    if api_first and api_v and str(((prov or {}).get("type_of_policy") or {}).get("source")
                                   or "") in _API_SOURCES and not api_placeholder(api_v):
        return expand_product(api_v)
    prim = (pp or {}).get("primary") or {}
    return (str(prim.get("policy_type") or "").strip()
            if prim.get("source_document") else "") or str(
        (fields or {}).get("type_of_policy") or "").strip()


def _fact(doc: Dict[str, Any], key: str) -> str:
    v = (doc.get("fields") or {}).get(key)
    return re.sub(r"\s+", " ", str(v)).strip() if isinstance(v, (str, int, float)) else ""


def _is_contract(doc: Dict[str, Any]) -> bool:
    """A document read AS a policy (v2: S0 routed it to the native read; v1: a POLICY /
    ENDORSEMENT document the structured pass did not skip)."""
    rt = doc.get("policy_route")
    if isinstance(rt, dict):
        return bool(rt.get("read"))
    # Skipping a structured extraction is not evidence that the source was
    # never supplied. Documentary identity and applicability are separate.
    return str(doc.get("doc_type") or "").upper() in ("POLICY", "ENDORSEMENT")


def _schedule_score(doc: Dict[str, Any], pages: List[Tuple[int, str]]) -> int:
    """How much of a policy schedule a document carries: its own core facts and a
    printed total. A claim summary that quotes a policy number scores low."""
    score = sum(1 for k in ("insured", "insurer", "policy_period", "risk_location",
                            "occupancy", "type_of_policy") if _fact(doc, k))
    if printed_total_si(pages):
        score += 2
    if schedule_title(pages):
        score += 1
    return score


def excess_wording(doc: Dict[str, Any]) -> List[str]:
    """The policy's own deductible / excess wording, as printed, from a GROUNDED
    provision of the native read (wording present, origin verified). One line per
    numbered item. [] when the read carries none (v1 reads are not grounded)."""
    pol = ((doc.get("policy_read") or {}).get("policy") or {})
    out: List[str] = []
    for p in pol.get("provisions") or []:
        if not isinstance(p, dict):
            continue
        if (p.get("provision_type") not in ("deductible_clause", "excess", "deductible")
                or p.get("wording_status") != "present"
                or (p.get("origin") or {}).get("grounding") != "verified"):
            continue
        w = re.sub(r"[¿■]", " ", str(p.get("wording") or ""))
        w = re.sub(r"^\s*(?:excess|deductible)s?\s*(?:/\s*(?:excess|deductible)s?)?\s*:\s*", "",
                   w, flags=re.I)
        parts = [x.strip() for x in re.split(r"\s(?=\d{1,2}\.\s)", w) if x.strip()]
        head = [x for x in parts if not re.match(r"^\d{1,2}\.\s", x)]
        items = [re.sub(r"\s+", " ", x) for x in parts if re.match(r"^\d{1,2}\.\s", x)]
        out += items or [re.sub(r"\s+", " ", " ".join(head))]
    return [x for x in dict.fromkeys(out) if x]


def coverage_schedule_entries(pages: List[Tuple[int, str]]) -> List[Dict[str, Any]]:
    """Read adjacent description/amount cells, retaining scope and effective date.

    This is a documentary inventory, not an applicability decision. Repeated
    schedule printings are deduplicated; unrelated coverages are never summed.
    Column-major text is deliberately not paired by position.
    """
    import html
    entries, seen = [], set()
    for page, source in pages:
        text = re.sub(r"</(?:td|th|tr)>|<br\s*/?>", "\n", source, flags=re.I)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        lines = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines() if x.strip()]
        if not (re.search(r"\bdescription\b", text, re.I) and
                re.search(r"sum\s+insured", text, re.I)):
            continue
        for i, description in enumerate(lines[:-1]):
            coverage = next((name for name, rx in (
                ("Fire", r"^fire\b"), ("Burglary", r"^burglary\b"),
                ("Machinery Breakdown", r"^machinery\s+breakdown\b"),
                ("Public Liability", r"^public\s+liability\b")) if re.search(rx, description, re.I)), "")
            if not coverage or not re.fullmatch(r"(?:Rs\.?\s*|INR\s*)?\d[\d,]*(?:\.\d{2})?", lines[i+1], re.I):
                continue
            amount = money_value(re.sub(r"^(?:Rs\.?|INR)\s*", "", lines[i+1], flags=re.I))
            if amount is None:
                continue
            effective = re.search(r"effective\s+date\s*[:.-]?\s*(\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{4})",
                                  description, re.I)
            date_text = effective.group(1) if effective else ""
            key = (coverage, re.sub(r"\W+", "", description.lower()), amount, date_text)
            if key in seen:
                continue
            seen.add(key)
            entries.append({"coverage": coverage, "description": description, "amount": amount,
                            "figure": indian_grouping(amount), "effective_date": date_text,
                            "entry_role": "dated_schedule_entry" if date_text else "base_schedule_entry",
                            "location_reference": bool(re.search(r"annexure|attached\s+schedule", description, re.I)),
                            "scope": "scheduled overall; beneficiary/location limit unverified",
                            "status": "DOCUMENTED", "page": page})
    return entries


# 'Section 2: Burglary', 'Section 10 a: Public Liability' -- a numbered policy section
# heading (a statute's 'Section 41 of the Act' carries no colon and is never one)
_SECTION_HEAD_RE = re.compile(r"\bSection\s*\d+\s*[a-z]?\s*:\s*-?\s*([A-Z][A-Za-z&/ ]{2,40}?)"
                              r"(?=\s*(?::|-|–|\bExtension\b|\bExcess\b|\bCover\b|$|\n|[.,;]))")


def excess_section_hint(condition: str, page_text: str) -> str:
    """The policy section a located excess clause is printed under: a section heading in
    the clause itself, else the nearest one before it on its page (within 600 characters
    of running text). '' when none -- a general provision."""
    own = list(_SECTION_HEAD_RE.finditer(condition or ""))
    if own:
        return own[-1].group(1).strip()
    flat = re.sub(r"-\s*\n\s*", "", str(page_text or ""))
    flat = re.sub(r"\s+", " ", flat)
    key = re.sub(r"\s+", " ", re.sub(r"-\s*\n\s*", "", condition or "")).strip()[:30]
    at = flat.find(key) if key else -1
    if at < 0:
        return ""
    heads = list(_SECTION_HEAD_RE.finditer(flat[max(0, at - 600):at]))
    return heads[-1].group(1).strip() if heads else ""


def fire_schedule_summary(primary: Dict[str, Any], loss_date: Any = None,
                          section: str = "Fire") -> Dict[str, Any]:
    """The sums insured the schedule prints for ONE section (Fire; Burglary for a theft):
    its base entry and the entries ADDED with an effective date. An addition effective after
    the date of loss is not in force for this loss (stated, never counted); the total is the
    base plus the ONE addition in force -- several additions are never added blindly (their
    relation needs the endorsement wording). Documentary arithmetic of the policy's overall
    figures, never the sum insured of the affected location: `requires_review` always.
    {} when the schedule prints no base + dated entries for the section."""
    from datetime import datetime
    from backend.rag.repo_fill import parse_any_date
    rows = [r for r in primary.get("coverage_schedule") or [] if r.get("coverage") == section]
    base = [r for r in rows if r.get("entry_role") == "base_schedule_entry"]
    dated = [r for r in rows if r.get("entry_role") == "dated_schedule_entry"]
    if not dated or len(base) != 1:
        return {}

    def _d(v):
        s = parse_any_date(v) if v else ""
        try:
            return datetime.strptime(s, "%d-%m-%Y") if s else None
        except ValueError:
            return None
    loss = loss_date if isinstance(loss_date, datetime) else _d(loss_date)
    out = [dict(base[0], in_force=True)]
    for r in dated:
        eff = _d(r.get("effective_date"))
        out.append(dict(r, effective=eff.strftime("%d-%m-%Y") if eff else str(r.get("effective_date") or ""),
                        in_force=not (loss and eff and eff > loss)))
    added = [r for r in out[1:] if r["in_force"]]
    total = base[0]["amount"] + (added[0]["amount"] if added else 0) if len(added) <= 1 else None
    located = any(r.get("location_reference") for r in rows)
    return {"section": section, "rows": out, "added": added, "total": total,
            "total_figure": indian_grouping(total) if total is not None else "",
            "location_reference": located, "loss_date_compared": bool(loss), "requires_review": True}


def build_policy_particulars(repo: Dict[str, Any],
                             pages: List[Tuple[str, int, str]],
                             case_policy_no: str = "",
                             upload_dir: str = "") -> Dict[str, Any]:
    """{'version', 'primary': {...} | None, 'related': [...], 'notes': [...],
    'claim_references': [...]} — see the module docstring. Pure apart from reading the
    case's own PDFs for table geometry."""
    docs = (repo or {}).get("documents") or {}
    by_doc: Dict[str, List[Tuple[int, str]]] = {}
    for fn, p, t in pages or []:
        by_doc.setdefault(fn, []).append((p, t))
    refs = claim_references(by_doc)

    contracts: Dict[str, List[str]] = {}            # normalised policy no -> documents
    for fn, d in docs.items():
        if isinstance(d, dict) and _is_contract(d) and _fact(d, "policy_no"):
            contracts.setdefault(_norm_no(_fact(d, "policy_no")), []).append(fn)

    def best_doc(pn: str) -> str:
        cands = contracts.get(pn) or []
        ranked = sorted(cands, key=lambda f: (-_schedule_score(docs[f], by_doc.get(f, [])), f))
        return ranked[0] if ranked else ""

    def record(pn: str, role: str) -> Dict[str, Any]:
        fn = best_doc(pn)
        d = docs.get(fn) or {}
        pgs = by_doc.get(fn, [])
        tot = printed_total_si(pgs) or native_total_si(d.get("policy_read") or {})
        ref = next((r for r in refs if _norm_no(r["policy_no"]) == pn), {})
        claim, why = claim_for_policy(refs, pn, n_policies=max(1, len(contracts)))
        rec = {"role": role, "policy_no": _fact(d, "policy_no") or ref.get("policy_no", ""),
               "policy_type": schedule_title(pgs) or _fact(d, "type_of_policy")
               or ref.get("policy_type", ""),
               "policy_period": _fact(d, "policy_period"),
               "insurer": str((d.get("fields") or {}).get("insurer") or "").strip(),
               "risk_location": _fact(d, "risk_location"),
               "occupancy": _fact(d, "occupancy"),
               "claim_no": claim, "claim_no_basis": why,
               "source_document": fn,
               "financiers": financiers(pgs),
               "bank_clause": any(_BANK_CLAUSE_RE.search(_flat(t)) for _, t in pgs),
               "scope_restrictions": scope_restrictions(pgs),
               "location_scope": location_scope(pgs),
               "coinsurance": coinsurance(pgs, str((d.get("fields") or {}).get("insurer") or "")),
               "total_si": None, "items": [], "excess": excess_wording(d)}
        rec["coverage_schedule"] = [dict(r, document=fn) for r in coverage_schedule_entries(pgs)]
        # Reuse the loss-independent excess locator when the semantic extraction
        # omitted a printed clause. Located wording never decides deductibility.
        from backend.rag.repo_fill import recorded_excess_candidates
        rec["recorded_excess"] = [dict(r, section_hint=excess_section_hint(
            str(r.get("condition") or ""), next((t for p, t in pgs if p == r.get("page")), "")))
            for r in recorded_excess_candidates(fn, [{"page": p, "text": t} for p, t in pgs])]
        # Two printed totals that disagree (a schedule's policy-level figure and an
        # annexure's own total, say) are NOT one total: neither is chosen, neither is
        # added to the other -- both are kept with their basis for reconciliation.
        _cands: Dict[int, Dict[str, Any]] = {}
        for c in reference_si_rows(d) + printed_totals_si(pgs):
            _cands.setdefault(c["amount"], dict(c, document=fn))
        if len(_cands) > 1:
            rec["total_si_conflict"] = list(_cands.values())
            tot = None
        if tot:
            rec["total_si"] = dict(tot, figure=indian_grouping(tot["amount"]), document=fn)
            pdf = os.path.join(upload_dir, fn) if upload_dir and fn else ""
            geo = schedule_item_rows(pdf, tot["amount"], prefer_page=tot.get("page"))
            if geo and any(_LIMIT_ROW_RE.search(str(r.get("description") or ""))
                           for r in geo.get("rows") or []):
                geo = {}            # a limit "adding up" to the total is coincidence, not a schedule
            if geo:
                rec["items"] = [dict(r, page=geo["page"], document=fn,
                                     amount=indian_grouping(r["value"]))
                                for r in geo["rows"]]
                rec["items_method"] = "schedule table geometry; amounts add up to the printed total"
        elif ref.get("sum_insured") and not rec.get("total_si_conflict"):
            v = money_value(re.sub(r"(?i)^(?:rs\.?|inr|₹)\s*", "", ref["sum_insured"]))
            if v:
                rec["total_si"] = {"amount": v, "figure": indian_grouping(v),
                                   "method": "claim_correspondence",
                                   "document": ", ".join(ref.get("documents") or [])}
        if not fn:
            rec["source_document"] = ""
            rec["policy_document"] = "not supplied"
        return rec

    primary_pn = _norm_no(case_policy_no)
    if not primary_pn or (primary_pn not in contracts
                          and not any(_norm_no(r["policy_no"]) == primary_pn for r in refs)):
        ranked = sorted(contracts, key=lambda pn: -max(
            _schedule_score(docs[f], by_doc.get(f, [])) for f in contracts[pn]))
        primary_pn = ranked[0] if ranked else primary_pn
    out: Dict[str, Any] = {"version": VERSION, "primary": None, "related": [],
                           "notes": [], "claim_references": refs}
    if not primary_pn:
        return out
    out["primary"] = record(primary_pn, "primary")
    related_pns = [pn for pn in contracts if pn != primary_pn]
    related_pns += [_norm_no(r["policy_no"]) for r in refs
                    if r["policy_no"] and _norm_no(r["policy_no"]) not in related_pns
                    and _norm_no(r["policy_no"]) != primary_pn]
    prim = out["primary"]
    for pn in dict.fromkeys(related_pns):
        rec = record(pn, "related")
        named = [r for r in refs if _norm_no(r["policy_no"]) == pn]
        rec["relationship"] = ("named with this loss in the claim correspondence"
                               + (f" (claim no. {rec['claim_no']})" if rec["claim_no"] else "")
                               if named else
                               "policy document supplied with the case; its relation to "
                               "this loss is not stated in the documents")
        label = " ".join(x for x in (rec.get("policy_type"),
                                     *(r.get("policy_type", "") for r in named)) if x)
        lt = _tokens(label)
        overlaps = [it for it in prim.get("items") or []
                    if lt and _tokens(it["description"]) and _tokens(it["description"]) <= lt]
        if overlaps:
            rec["overlap"] = [{"primary_item": it["description"], "primary_si": it["amount"]}
                              for it in overlaps]
            out["notes"].append(
                "CONCURRENT_COVER_POSSIBLE: Policy No. %s (%s, Sum Insured %s) and the item "
                "'%s' of the primary Policy No. %s (Sum Insured %s) may cover the same "
                "property; contribution / allocation to be confirmed — the sums insured are "
                "not added together"
                % (rec["policy_no"], rec.get("policy_type") or "related policy",
                   ("Rs. " + rec["total_si"]["figure"]) if rec.get("total_si") else "not stated",
                   overlaps[0]["description"], prim["policy_no"],
                   "Rs. " + overlaps[0]["amount"]))
        out["notes"].append("RELATED_POLICY: Policy No. %s%s — %s; kept separate from the "
                            "primary policy" % (rec["policy_no"],
                                                f" ({rec['policy_type']})" if rec.get("policy_type") else "",
                                                rec["relationship"]))
        out["related"].append(rec)
    if prim.get("claim_no_basis", "").startswith("CLAIM_NO_CONFLICT"):
        out["notes"].append(prim["claim_no_basis"] + " — the documents give more than one "
                            "claim number for Policy No. " + prim["policy_no"])
    return out


# Words that name WHERE something is or a fitting ON it ("ceiling tube lights" are
# not the ceiling), or nothing at all: never enough to tie property to a schedule item.
_NOT_DISTINCTIVE = {"ceiling", "floor", "wall", "room", "area", "set", "unit", "no", "nos",
                    "new", "old", "two", "one", "side", "open", "front", "rear", "main",
                    "entry", "door", "type", "white", "color", "colour", "approx", "approximately"}


def _stem(w: str) -> str:
    for suf in ("ies", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[:-len(suf)] + ("y" if suf == "ies" else "")
    return w


def match_items(items: List[Dict[str, Any]], names: Iterable[str]) -> Tuple[Dict[str, List[str]], List[str]]:
    """({schedule item description: [affected property names]}, [unmatched names]).

    Conservative and deterministic: an affected item relates to a schedule item only
    through a word of its OWN NAME that occurs in exactly ONE schedule item's printed
    description. Ambiguous property (a 'vehicle' when the schedule lists two kinds
    of cars) stays unmatched -- the allocation is the surveyor's."""
    toks = [{_stem(w) for w in re.findall(r"[a-z0-9]+", str(it.get("description") or "").lower())
             if w not in _GENERIC} for it in items or []]
    owners: Dict[str, List[int]] = {}
    for i, ts in enumerate(toks):
        for t in ts:
            owners.setdefault(t, []).append(i)
    matched: Dict[str, List[str]] = {}
    unmatched: List[str] = []
    for nm in dict.fromkeys(n.strip() for n in names or [] if str(n).strip()):
        hit = {owners[t][0] for t in (_stem(w) for w in re.findall(r"[a-z0-9]+", nm.lower()))
               if t not in _NOT_DISTINCTIVE and t not in _GENERIC and len(owners.get(t, [])) == 1}
        if len(hit) == 1:
            matched.setdefault(items[hit.pop()]["description"], []).append(nm)
        else:
            unmatched.append(nm)
    return matched, unmatched


_HELD_FOR_OTHERS = re.compile(r"\bcustomers?'?s?\b|\bin\s+trust\b|\bon\s+commission\b|"
                              r"\bthird[\s-]+part(?:y|ies)\b|\bheld\s+for\b", re.I)


def items_held_for_others(items: List[Dict[str, Any]]) -> List[str]:
    """Schedule items that by their own wording are other people's property held by
    the insured (customers' goods, goods in trust / on commission)."""
    return [str(it.get("description") or "") for it in items or []
            if _HELD_FOR_OTHERS.search(str(it.get("description") or ""))]


def dumps(pp: Dict[str, Any]) -> str:
    return json.dumps(pp, ensure_ascii=False, sort_keys=True)


def loads(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        d = json.loads(v or "{}")
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


if __name__ == "__main__":                                   # self-check, offline
    assert words_to_number("Indian Rupees Twelve Crores Forty Lakhs") == 124000000
    assert words_to_number("Rupees Thirty-Five Lakhs") == 3500000
    assert words_to_number("One Lakh Seventy-Eight Thousand Five Hundred Fifty-Eight") == 178558
    assert indian_grouping(124000000) == "12,40,00,000"
    assert money_value("3,10,00,000") == 31000000 and money_value("12,345") == 12345
    refs = claim_references({"m": [(1, "1- Alpha Cover Claim Number 1111/22/3333/0001 "
                                        "Policy No. 9999/11/2026/1 Sum Insured Rs.10,00,000/- "
                                        "2-Beta Cover Claim Number 1111/48/3333/0002 Policy No. "
                                        "9999/48/2027/2 Sum Insured Rs.5,00,000/-")]})
    assert {(r["claim_no"], r["policy_no"]) for r in refs} == {
        ("1111/22/3333/0001", "9999/11/2026/1"), ("1111/48/3333/0002", "9999/48/2027/2")}
    assert claim_for_policy(refs, "9999/48/2027/2", 2)[0] == "1111/48/3333/0002"
    print("policy_particulars self-check OK")


def total_si_conflict_note(pp: Dict[str, Any]) -> str:
    """One '; '-free FACT_CONFLICT line naming every printed total of the primary policy
    when they disagree ('' otherwise)."""
    prim = (pp or {}).get("primary") or {}
    cs = [c for c in prim.get("total_si_conflict") or [] if isinstance(c, dict)]
    if len(cs) < 2:
        return ""
    return ("FACT_CONFLICT: total sum insured stated as " + " / ".join(
        "Rs. %s (%s)" % (c["figure"], str(c.get("basis") or "").replace(";", ",")) for c in cs)
            + " in Policy No. %s - the totals differ in scope or amount, none is chosen and none "
              "is added to another, requires reconciliation" % (prim.get("policy_no") or ""))

