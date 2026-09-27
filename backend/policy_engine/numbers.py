"""S4 — numbers, currency, percentages, formulas, dates, periods, references (P3).

PURE TEXT PARSING. Every function reads one string and returns what is PRINTED
there, in structured form, beside the verbatim text it came from. Nothing here
decides what a figure means for cover: no sum insured, sublimit, excess, cover,
section response or applicability is chosen (later phases do that, from these
facts). grounding.py attaches every parse to its P2 structural evidence.

Rules (tested in tools/test_policy_numbers.py):
  * the printed text is kept (raw) beside the normalised form; an ambiguous parse
    keeps its CANDIDATES and has no value — it is never turned into a certain number
  * currency is what a marker states, or unknown — never a default; an ambiguous
    marker ('$', '¥', 'dollars') stays unknown with its candidates
  * explicit zero, NIL, N/A, blank, dash, NOT COVERED, NOT SELECTED, INCLUDED, YES,
    NO, 'as per ...' and wording are different value states, never collapsed
  * a formula is kept as structure; it is computed only by evaluate_formula, and only
    when every base / reference is bound to a grounded amount in one currency
  * a date whose day / month order the text does not establish stays ambiguous
    (01/02/2026); 13/02/2026 resolves because only one order is a valid date
  * a reference ('as per Annexure', 'Memo 6', 'Testing Period Excess') is kept as
    text and marked unresolved — its content is never filled in here
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Sequence, Tuple

from backend.policy_engine.model import C, D, L, _Rec
from backend.policy_engine import ontology as O
from backend.policy_engine.ontology import Term, UnknownTerm


# ═════════════════════════════════════════════════════════════════════════════
# Records
# ═════════════════════════════════════════════════════════════════════════════
class _ListInit:
    """C(..., None) list fields come back as None from JSON; use []."""

    def __post_init__(self):
        for name in ("ambiguities",):
            if hasattr(self, name) and getattr(self, name) is None:
                setattr(self, name, [])


@dataclass
class ParsedNumber(_ListInit, _Rec):
    raw: str                                   # the expression as printed (marker, scale, suffix included)
    kind: str = C("numeric_fact_kind")         # amount | number | percentage | multiplier
    digits: str = ""                           # the numeral as printed ("10,00,00,000")
    normalized: Optional[str] = None           # exact decimal string; None when ambiguous
    value: Optional[float] = None              # None when ambiguous
    grouping: str = "none"                     # none | indian | western | indian_or_western | european | irregular
    scale_word: Optional[str] = None           # 'crore', 'lakhs', 'Cr', 'million' ... as printed
    scale: Optional[int] = None
    currency_marker: Optional[str] = None      # as printed: '₹', 'Rs.', 'INR', 'US$', '$' ...
    currency_code: Optional[str] = None        # ISO code only when the marker is unambiguous
    currency_candidates: List[str] = L()       # for an ambiguous marker
    negative: bool = False
    unit: Optional[str] = None                 # days / months / persons / kW ... (never money)
    ambiguities: List[str] = C("parse_ambiguity", None)
    candidates: List[str] = L()                # alternative normalised readings
    confidence: str = C("confidence", "medium")
    start: int = 0
    end: int = 0


@dataclass
class DateParse(_ListInit, _Rec):
    raw: str
    normalized: Optional[str] = None           # ISO (YYYY-MM-DD / YYYY-MM / YYYY); None when ambiguous
    precision: Optional[str] = C("date_precision", None)
    fmt: str = ""                              # dmy | mdy | ymd | d_month_y | month_d_y | month_y | y
    ambiguities: List[str] = C("parse_ambiguity", None)
    candidates: List[str] = L()
    order_source: Optional[str] = None         # where a day/month order came from ('text', 'context', 'unique')
    start: int = 0
    end: int = 0


@dataclass
class RefMention(_Rec):
    raw: str
    target_type: str = C("reference_target_type")
    target_text: str = ""
    target_id: Optional[str] = None
    resolution_status: str = C("reference_resolution", "unresolved")
    start: int = 0
    end: int = 0


@dataclass
class Formula(_Rec):
    raw_formula: str
    operator: Optional[str] = C("formula_operator", None)
    percentage: Optional[float] = None
    multiplier: Optional[float] = None
    base_ref: Optional[str] = None             # 'claim amount', 'Total Sum Insured', 'AOG excess' — text only
    minimum_amount: Optional[ParsedNumber] = None
    minimum_ref: Optional[str] = None
    maximum_amount: Optional[ParsedNumber] = None
    maximum_ref: Optional[str] = None
    comparison_rule: Optional[str] = C("formula_comparison", None)
    operands: List[str] = L()                  # min_of / max_of / whichever operands, verbatim
    references: List[str] = L()                # every textual input the formula needs bound
    resolution_status: Optional[str] = C("reference_resolution", None)   # None = nothing to resolve
    base_stated: bool = True                   # False: a percentage / multiple printed with no base
    reason_code: Optional[str] = C("reason_code", None)
    result: Optional[str] = None               # only from evaluate_formula
    result_currency: Optional[str] = None
    start: int = 0
    end: int = 0


@dataclass
class TemporalExpr(_Rec):
    raw: str
    kind: str = C("temporal_kind")
    start_date: Optional[DateParse] = None
    end_date: Optional[DateParse] = None
    duration_value: Optional[float] = None
    duration_unit: Optional[str] = None
    anchor_text: Optional[str] = None          # 'the date of commissioning' — unresolved text
    label_raw: Optional[str] = None            # the printed label near the expression
    trigger: Optional[Term] = D("temporal_trigger", None)
    start: int = 0
    end: int = 0


@dataclass
class ExchangeRateExpr(_Rec):
    raw: str
    from_code: str
    to_code: str
    rate: str                                  # exact decimal string: 1 from_code = rate to_code
    start: int = 0
    end: int = 0


# ═════════════════════════════════════════════════════════════════════════════
# Currency markers
# ═════════════════════════════════════════════════════════════════════════════
# ISO 4217 codes recognised as a marker when printed in capitals next to a figure.
# Common English capital words that are also codes (ALL, TOP, CUP ...) are left out.
ISO_CODES = frozenset(
    "AED AUD BDT BHD BRL CAD CHF CNY DKK EGP EUR GBP HKD IDR ILS INR JPY KES KRW KWD LKR MUR "
    "MYR NOK NPR NZD OMR PHP PKR QAR RUB SAR SEK SGD THB TWD USD VND ZAR".split())
_DOLLARS = ["USD", "AUD", "CAD", "HKD", "NZD", "SGD"]
# marker (lower-case, internal spaces removed) -> ISO code, or None + candidates
_MARKERS: Dict[str, Tuple[Optional[str], List[str]]] = {
    "₹": ("INR", []), "rs": ("INR", []), "rs.": ("INR", []), "inr": ("INR", []),
    "rupees": ("INR", []), "indianrupees": ("INR", []),
    "usd": ("USD", []), "us$": ("USD", []), "usdollars": ("USD", []),
    "eur": ("EUR", []), "€": ("EUR", []), "euro": ("EUR", []), "euros": ("EUR", []),
    "gbp": ("GBP", []), "£": ("GBP", []), "poundssterling": ("GBP", []),
    "jpy": ("JPY", []),
    "$": (None, _DOLLARS), "dollar": (None, _DOLLARS), "dollars": (None, _DOLLARS),
    "¥": (None, ["JPY", "CNY"]),
}
_MK = (r"indian\s+rupees|us\s+dollars|pounds\s+sterling|rupees|dollars?|euros?|"
       r"us\s?\$|rs\.?|inr|usd|eur|gbp|jpy|₹|€|£|¥|\$")
_ISO_TOKEN = r"(?-i:[A-Z]{3})"
# a marker as a standalone token (header / label / beside a figure)
_MARKER_RE = re.compile(r"(?<![A-Za-z])(?:(%s)|(%s))(?![A-Za-z])" % (_MK, _ISO_TOKEN), re.I)
_PREFIX_RE = re.compile(r"(?<![A-Za-z])(?:(%s)|(%s))\s*[:.]?\s*$" % (_MK, _ISO_TOKEN), re.I)
_SUFFIX_RE = re.compile(r"^\s*(?:/-)?\s*(?:(indian\s+rupees|us\s+dollars|rupees|dollars?|euros?|inr|usd|eur|gbp|jpy)"
                        r"|(%s))(?![A-Za-z])" % _ISO_TOKEN, re.I)


def marker_code(marker: str) -> Tuple[Optional[str], List[str]]:
    """(ISO code, candidates) for a printed marker. Unknown marker -> (None, [])."""
    m = re.sub(r"\s+", "", marker or "")
    if m.isupper() and m in ISO_CODES:
        return m, []
    code, cands = _MARKERS.get(m.lower(), (None, []))
    return code, list(cands)


def currency_markers(text: str) -> List[Tuple[str, Optional[str], List[str], int, int]]:
    """Every currency marker printed in a header / label / caption:
    (marker, code or None, candidates, start, end). ISO codes only in capitals."""
    out = []
    for m in _MARKER_RE.finditer(text or ""):
        tok = m.group(0)
        if m.group(2) and tok not in ISO_CODES:
            continue
        code, cands = marker_code(tok)
        if code or cands:
            out.append((tok, code, cands, m.start(), m.end()))
    return out


# ═════════════════════════════════════════════════════════════════════════════
# Numbers
# ═════════════════════════════════════════════════════════════════════════════
_RUN = re.compile(r"\d(?:[\d,.]*\d)?")
_SCALE = re.compile(r"^\s*(lakhs?|lacs?|lakh|crores?|crs?\b\.?|millions?|mn\b|billions?|bn\b|thousands?)", re.I)
_SCALES = (("lakh", 10 ** 5), ("lac", 10 ** 5), ("crore", 10 ** 7), ("cr", 10 ** 7), ("million", 10 ** 6),
           ("mn", 10 ** 6), ("billion", 10 ** 9), ("bn", 10 ** 9), ("thousand", 10 ** 3))
_PCT = re.compile(r"^\s*(%|per\s?cent\b|percent(?:age)?\b|pct\b)", re.I)
_MULT = re.compile(r"^(?:\s*times\b|x(?![A-Za-z0-9]))", re.I)
_SLASH_DASH = re.compile(r"^\s*/-")
_UNIT = re.compile(r"^\s*(days?|months?|years?|yrs?|weeks?|hours?|hrs?|persons?|employees?|kwp?|mw|kva|mva|hp|rpm|"
                   r"kms?|kgs?|tons?|mt|sq\.?\s?ft|sq\.?\s?m|nos?\b\.?|units?)(?![A-Za-z])", re.I)
_ORDINAL = re.compile(r"^(st|nd|rd|th)\b", re.I)
_ID_LABEL = re.compile(r"(?:\bno|\bnumber|\bcode|\bid|\btel|\bph(?:one)?|\bmobile|\bmob|\bpin(?:\s*code)?|\bgstin|"
                       r"\bpan|\ba/?c|\baccount|\bfax|\bsac|\bhsn|\bcin|\bdl|\bref)\s*[:.#-]*\s*$", re.I)


def _dec(s: str) -> Decimal:
    return Decimal(s)


def _fmt(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return "0" if s in ("-0", "") else s


def _comma_grouping(groups: List[str]) -> str:
    first, mids = groups[0], groups[1:-1]
    if not mids:
        return "indian_or_western" if 1 <= len(first) <= 2 else ("western" if len(first) == 3 else "irregular")
    if 1 <= len(first) <= 3 and all(len(m) == 3 for m in mids):
        return "western"
    if 1 <= len(first) <= 2 and all(len(m) == 2 for m in mids):
        return "indian"
    return "irregular"


def parse_numeral(tok: str, decimal_hint: bool = False):
    """A printed numeral -> (Decimal or None, grouping, candidates, ambiguity or None).
    None + no candidates = not a numeral (a section number like 2.4.2).
    decimal_hint: a following % / scale word proves a single dot is a decimal point."""
    try:
        if "," in tok and "." in tok:
            if tok.rfind(",") > tok.rfind("."):                       # 1.250.000,50 (European)
                ints, dec = tok.rsplit(",", 1)
                groups = ints.split(".")
                if len(dec) in (1, 2) and 1 <= len(groups[0]) <= 3 and all(len(g) == 3 for g in groups[1:]):
                    return _dec("".join(groups) + "." + dec), "european", [], None
                return None, "irregular", [], None
            ints, dec = tok.split(".", 1)
            if "." in dec:
                return None, "irregular", [], None
            groups = ints.split(",")
            if len(groups[-1]) != 3:
                return None, "irregular", [], None
            return _dec("".join(groups) + "." + dec), _comma_grouping(groups), [], None
        if "," in tok:
            groups = tok.split(",")
            if len(groups[-1]) != 3:                                  # 12,50 / 100,000,00 — decimal comma or a typo
                cands = ["".join(groups)]
                if len(groups[-1]) in (1, 2):
                    cands.append(_fmt(_dec("".join(groups[:-1]) + "." + groups[-1])))
                return None, "irregular", sorted(set(cands)), "decimal_separator"
            return _dec("".join(groups)), _comma_grouping(groups), [], None
        if "." in tok:
            parts = tok.split(".")
            if len(parts) > 2:
                if 1 <= len(parts[0]) <= 3 and all(len(p) == 3 for p in parts[1:]):
                    return _dec("".join(parts)), "european", [], None      # 1.250.000
                return None, "irregular", [], None                          # 2.4.2 — not a numeral
            ip, dp = parts
            if len(dp) == 3 and ip[0] != "0" and len(ip) <= 3 and not decimal_hint:
                return None, "irregular", [_fmt(_dec(tok)), ip + dp], "decimal_separator"   # 1.250
            return _dec(tok), "none", [], None
        return _dec(tok), "none", [], None
    except InvalidOperation:
        return None, "irregular", [], None


def _scale_of(word: str) -> int:
    w = word.lower().rstrip(".")
    for k, f in _SCALES:
        if w.startswith(k):
            return f
    raise ValueError(word)


def scan_numbers(text: str, whole: bool = False, exclude: Sequence[Tuple[int, int]] = ()) -> List[ParsedNumber]:
    """Every numeric expression in `text`, in order.

    whole=True  the text is one value slot (a table cell): a bare number of any size
                is a number. whole=False (prose): a bare, unmarked, ungrouped integer is
                kept only when it has >= 3 digits, no leading zero, is not a year and is
                not labelled as an identifier (No. / Tel / PIN / GSTIN ...); a numeral
                inside an identifier token (ABC0001-01, SU-20, 0123-456) is never a
                number. `exclude` = spans already read as dates."""
    t = text or ""
    out: List[ParsedNumber] = []
    for m in _RUN.finditer(t):
        s, e = m.start(), m.end()
        if any(a <= s < b or a < e <= b for a, b in exclude):
            continue
        tok = m.group(0)
        before, after = t[:s], t[e:]
        pre = _PREFIX_RE.search(before[-24:])
        if pre and pre.group(2) and pre.group(2) not in ISO_CODES:
            pre = None
        # suffixes, in printed order: scale -> % / times -> /- -> currency -> unit
        pos = e
        scale_word = scale = None
        sm = _SCALE.match(t[pos:])
        if sm:
            scale_word, scale = sm.group(1), _scale_of(sm.group(1))
            pos += sm.end()
        pct = _PCT.match(t[pos:])
        mult = None if pct else _MULT.match(t[pos:])
        if pct:
            pos += pct.end()
        elif mult:
            pos += mult.end()
        sd = _SLASH_DASH.match(t[pos:])
        if sd:
            pos += sd.end()
        suf = None if (pre or pct or mult) else _SUFFIX_RE.match(t[pos:])
        if suf and suf.group(2) and suf.group(2) not in ISO_CODES:
            suf = None
        if suf:
            pos += suf.end()
        unit = None
        if not (pre or suf or pct or mult or scale):
            um = _UNIT.match(t[pos:])
            if um:
                unit = um.group(1)
                pos += um.end()
        # identifier / ordinal guards
        if _ORDINAL.match(after):
            continue
        prev = t[s - 1] if s else ""
        prev2 = t[s - 2] if s >= 2 else ""
        marked = bool(pre or suf)
        if prev and not marked:
            if prev.isalpha() or prev in "_@#/":
                continue
            if prev == "." and prev2.isalpha():
                continue
            if prev == "-" and prev2.isalnum() and not pct:
                continue
        if pos == e:                                   # nothing consumed after the numeral
            nxt = after[:1]
            if nxt and (nxt.isalpha() or nxt in "@_" or (nxt in "/-" and after[1:2].isdigit())):
                continue
        negative = prev == "-" and (s < 2 or prev2 in " (\t=\n") and not pct
        val, grouping, cands, amb = parse_numeral(tok, decimal_hint=bool(pct or scale))
        if val is None and not cands:
            continue
        bare = not (marked or pct or mult or scale or sd or unit)
        if bare and not whole:
            if "," not in tok and "." not in tok:
                if len(tok) < 3 or tok[0] == "0" or len(tok) > 12:
                    continue
                if len(tok) == 4 and 1900 <= int(tok) <= 2100:
                    continue
                if _ID_LABEL.search(before[-24:]):
                    continue
        if bare and whole and "," not in tok and "." not in tok and (len(tok) > 15 or (len(tok) > 1 and tok[0] == "0")):
            continue                                   # a code / policy / account number, not a figure
        marker = (pre.group(1) or pre.group(2)) if pre else ((suf.group(1) or suf.group(2)) if suf else None)
        code, ccands = marker_code(marker) if marker else (None, [])
        ambs = [amb] if amb else []
        if marker and not code and ccands:
            ambs.append("currency_marker")
        if val is not None:
            if scale:
                val = val * scale
            if negative:
                val = -val
        kind = "percentage" if pct else "multiplier" if mult else "amount" if (marker or scale or sd) else "number"
        start = pre.start() + max(0, len(before) - 24) if pre else (s - 1 if negative else s)
        conf = "high" if whole else ("medium" if not bare else "low")
        if ambs and "decimal_separator" in ambs:
            conf = "low"
        out.append(ParsedNumber(
            raw=t[start:pos].strip(), kind=kind, digits=tok,
            normalized=_fmt(val) if val is not None else None,
            value=float(val) if val is not None else None,
            grouping=grouping, scale_word=scale_word, scale=scale,
            currency_marker=marker, currency_code=code, currency_candidates=ccands,
            negative=negative, unit=unit, ambiguities=ambs,
            candidates=[("-" if negative else "") + _fmt(_dec(c) * (scale or 1)) for c in cands] if cands else [],
            confidence=conf, start=start, end=pos))
    return out


# ═════════════════════════════════════════════════════════════════════════════
# Value states (one value slot)
# ═════════════════════════════════════════════════════════════════════════════
_STATE_WORDS = [
    ("nil", r"nil+"),
    ("na", r"n\.?\s*/?\s*a\.?|not\s+applicable"),
    ("dash", r"[-–—]{1,3}"),
    ("not_selected", r"not\s+(?:selected|opted|taken|availed)"),
    ("not_covered", r"not\s+(?:covered|insured)|excluded"),
    ("included", r"included|in[\s-]?built|opted|selected|availed"),
    ("covered", r"covered"),
    ("yes", r"yes"),
    ("no", r"no"),
]
_STATE_RES = [(st, re.compile(r"^(?:%s)$" % rx, re.I)) for st, rx in _STATE_WORDS]
_ANNEX_RE = re.compile(r"^(?:as\s+per|refer(?:\s+to)?|see|vide)\s+(?:the\s+)?(?:annexure|annex|appendix)\b", re.I)
_ASREF_RE = re.compile(r"^(?:as\s+per|refer(?:\s+to)?|see|vide|as)\s+(?:the\s+)?(?:policy\s+)?"
                       r"(?:schedule|wording|policy|memo(?:randum)?|clause|endorsement|attached|enclosed|list|below|above)\b", re.I)


def _strip_marker(s: str) -> Tuple[str, Optional[str]]:
    m = re.match(r"^\s*(?:\(?\s*(%s)\s*\)?)\s*[:.]?\s*" % _MK, s, re.I)
    if m and m.end() < len(s):
        return s[m.end():], m.group(1)
    return s, None


def value_state(text: str) -> str:
    """The value state of ONE value slot. Never collapses: '0' is declared_zero,
    'NIL' nil, '' blank, '-' dash, 'NOT COVERED' not_covered, 'NOT SELECTED'
    not_selected, a number figure, letters wording, anything else unknown."""
    return parse_value(text)[0]


def parse_value(text: str) -> Tuple[str, List[ParsedNumber], Optional[RefMention]]:
    """(value_state, numbers, reference) of one value slot (a table cell)."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t:
        return "blank", [], None
    body, _marker = _strip_marker(t)
    core = body.strip().strip(".:;,()").strip()
    for st, rx in _STATE_RES:
        if rx.match(core):
            return st, [], None
    if _ANNEX_RE.match(core):
        return "as_per_annexure", [], (scan_references(t) or [None])[0]
    if _ASREF_RE.match(core):
        return "as_per_reference", [], (scan_references(t) or [None])[0]
    dates = scan_dates(t)
    nums = scan_numbers(t, whole=True, exclude=[(d.start, d.end) for d in dates])
    if len(nums) == 1 and not dates:
        rest = (t[:nums[0].start] + t[nums[0].end:])
        if not re.search(r"[A-Za-z0-9]", rest):
            n = nums[0]
            zero = n.normalized is not None and _dec(n.normalized) == 0
            return ("declared_zero" if zero else "figure"), nums, None
    if re.search(r"[A-Za-z0-9]", t):                  # text, or a code / identifier that is not a figure
        dates = scan_dates(t)
        return "wording", scan_numbers(t, exclude=[(d.start, d.end) for d in dates]), None
    return "unknown", [], None


# ═════════════════════════════════════════════════════════════════════════════
# Dates
# ═════════════════════════════════════════════════════════════════════════════
_MONTH_NAMES = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
_MONTH_NAMES.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
_MONTH_NAMES["sept"] = 9
_MON = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|" \
       r"jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)"
_D_NUM = re.compile(r"(?<![\w/.-])(\d{1,2})([/-])(\d{1,2})\2(\d{4}|\d{2})(?![\w/-]|\.\d)")
_D_DOT = re.compile(r"(?<![\w/.-])(\d{1,2})\.(\d{1,2})\.(\d{4})(?![\w/-]|\.\d)")
_D_ISO = re.compile(r"(?<![\w/.-])(\d{4})([/-])(\d{1,2})\2(\d{1,2})(?![\w/-]|\.\d)")
_D_DMY_T = re.compile(r"(?<![\w])(\d{1,2})(?:st|nd|rd|th)?[\s\-/.,]*(?:of\s+)?(%s)\b\.?[\s\-/.,']*(\d{4}|\d{2})(?![\d])" % _MON, re.I)
_D_MDY_T = re.compile(r"(?<![\w])(%s)\b\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)" % _MON, re.I)
_D_MY = re.compile(r"(?<![\w])(%s)\b\.?[\s,\-']*(\d{4})(?!\d)" % _MON, re.I)
_ORDER_HINT = re.compile(r"\b(dd|mm)\s*[/.-]\s*(mm|dd)\s*[/.-]\s*(?:yyyy|yy)\b", re.I)


def date_order_hint(text: str) -> Optional[str]:
    """'dmy' / 'mdy' when the text itself prints the format (DD/MM/YYYY); else None.
    Two different hints -> None."""
    found = {("dmy" if m.group(1).lower() == "dd" else "mdy") for m in _ORDER_HINT.finditer(text or "")
             if m.group(1).lower() != m.group(2).lower()}
    return found.pop() if len(found) == 1 else None


def _valid(y: int, mo: int, d: int) -> bool:
    return 1 <= mo <= 12 and 1 <= d <= calendar.monthrange(y, mo)[1] if 1 <= mo <= 12 and y > 0 else False


def _iso(y, mo=None, d=None) -> str:
    return "%04d" % y + ("-%02d" % mo if mo else "") + ("-%02d" % d if d else "")


def _years(ys: str) -> List[int]:
    return [int(ys)] if len(ys) == 4 else [2000 + int(ys), 1900 + int(ys)]


def _numeric_date(raw, a, b, ys, start, end, order) -> Optional[DateParse]:
    a, b = int(a), int(b)
    years = _years(ys)
    ambs = [] if len(ys) == 4 else ["two_digit_year"]
    readings = []                                         # (fmt, y, m, d)
    for y in years:
        if _valid(y, b, a):
            readings.append(("dmy", y, b, a))
        if _valid(y, a, b) and a != b:
            readings.append(("mdy", y, a, b))
    if not readings:
        return None
    fmts = {r[0] for r in readings}
    src = "unique"
    if len(fmts) > 1:
        if order in fmts:
            readings = [r for r in readings if r[0] == order]
            src = "context"
        else:
            ambs.append("day_month_order")
    elif a == b:
        src = "text"
    cands = sorted({_iso(y, m, d) for _, y, m, d in readings})
    fmt = readings[0][0] if len({r[0] for r in readings}) == 1 else "dmy_or_mdy"
    certain = len(cands) == 1 and not ambs
    return DateParse(raw=raw, normalized=cands[0] if certain else None, precision="day", fmt=fmt,
                     ambiguities=ambs, candidates=[] if certain else cands,
                     order_source=src if not ambs else None, start=start, end=end)


def scan_dates(text: str, order: Optional[str] = None) -> List[DateParse]:
    """Every date printed in `text`. order ('dmy' / 'mdy') only when the context
    ESTABLISHES it (date_order_hint, a labelled column); never from the country of
    the policy or the insurer."""
    t = text or ""
    out: List[DateParse] = []
    taken: List[Tuple[int, int]] = []

    def free(s, e):
        return not any(a < e and s < b for a, b in taken)

    for m in _D_ISO.finditer(t):
        y, mo, d = int(m.group(1)), int(m.group(3)), int(m.group(4))
        if _valid(y, mo, d) and free(m.start(), m.end()):
            out.append(DateParse(raw=m.group(0), normalized=_iso(y, mo, d), precision="day", fmt="ymd",
                                 order_source="text", start=m.start(), end=m.end()))
            taken.append((m.start(), m.end()))
    for rx in (_D_NUM, _D_DOT):
        for m in rx.finditer(t):
            if not free(m.start(), m.end()):
                continue
            g = m.groups()
            a, b, ys = (g[0], g[2], g[3]) if rx is _D_NUM else (g[0], g[1], g[2])
            dp = _numeric_date(m.group(0), a, b, ys, m.start(), m.end(), order)
            if dp:
                out.append(dp)
                taken.append((m.start(), m.end()))
    for rx, kind in ((_D_DMY_T, "d_month_y"), (_D_MDY_T, "month_d_y")):
        for m in rx.finditer(t):
            if not free(m.start(), m.end()):
                continue
            if kind == "d_month_y":
                d, mon, ys = m.group(1), m.group(2), m.group(3)
            else:
                mon, d, ys = m.group(1), m.group(2), m.group(3)
            mo = _MONTH_NAMES[mon.lower()]
            years = [y for y in _years(ys) if _valid(y, mo, int(d))]
            if not years:
                continue
            ambs = [] if len(ys) == 4 else ["two_digit_year"]
            cands = [_iso(y, mo, int(d)) for y in years]
            out.append(DateParse(raw=m.group(0), normalized=None if ambs else cands[0], precision="day", fmt=kind,
                                 ambiguities=ambs, candidates=cands if ambs else [], order_source="text",
                                 start=m.start(), end=m.end()))
            taken.append((m.start(), m.end()))
    for m in _D_MY.finditer(t):
        if free(m.start(), m.end()):
            mo, y = _MONTH_NAMES[m.group(1).lower()], int(m.group(2))
            out.append(DateParse(raw=m.group(0), normalized=_iso(y, mo), precision="month", fmt="month_y",
                                 order_source="text", start=m.start(), end=m.end()))
            taken.append((m.start(), m.end()))
    return sorted(out, key=lambda x: x.start)


def parse_date(text: str, order: Optional[str] = None) -> Optional[DateParse]:
    """ONE date that is the whole of `text` (a date cell); a bare year counts here only."""
    t = re.sub(r"\s+", " ", text or "").strip()
    ds = scan_dates(t, order)
    if len(ds) == 1 and not re.search(r"[A-Za-z0-9]", t[:ds[0].start] + t[ds[0].end:]):
        return ds[0]
    if re.fullmatch(r"(?:19|20)\d{2}", t):
        return DateParse(raw=t, normalized=t, precision="year", fmt="y", order_source="text", start=0, end=len(t))
    return None


# ═════════════════════════════════════════════════════════════════════════════
# Periods / temporal expressions
# ═════════════════════════════════════════════════════════════════════════════
_RANGE_JOIN = re.compile(r"^[\s(),:.]*(?:(?:\d{1,2}[:.]\d{2}(?:[:.]\d{2})?\s*(?:hrs?|hours|am|pm)?|midnight|noon|hrs?|hours|of|on|"
                         r"the|[\s(),:.])*)\s*(?:to|till|until|upto|up\s*to|through|[-–—])\s*"
                         r"(?:(?:midnight|noon|of|on|the|[\s(),:.])*)$", re.I)
_START_LEAD = re.compile(r"(?:with\s+effect\s+from|w\.?\s?e\.?\s?f\.?|effective\s+(?:from|date|on)|commencing\s+(?:from|on)|"
                         r"inception(?:\s+date)?|from)\s*[:\-]?\s*$", re.I)
_END_LEAD = re.compile(r"(?:valid\s+(?:until|till|upto|up\s+to)|until|till|up\s*to|expir\w*(?:\s+(?:on|date))?|"
                       r"ending\s+on|expiry\s+date)\s*[:\-]?\s*$", re.I)
_DURATION = re.compile(r"(?<![\w.:])(\d+(?:\.\d+)?)\s*(?:\(\s*[A-Za-z\s-]+\)\s*)?"
                       r"(days?|weeks?|months?|years?|yrs?|hours?|hrs?)(?![A-Za-z])", re.I)
_ANCHOR = re.compile(r"^\s*(?:from|after|following|of|since)\s+(?:the\s+)?(.{1,80}?)(?=[.;,)]|\s+(?:or|and|whichever|subject)\b|$)", re.I)
# printed label -> ontology temporal_trigger (when the vocabulary names it); others stay verbatim (unknown)
_TEMPORAL_LABELS = [
    (r"period\s+of\s+insurance|policy\s+period|insurance\s+period|period\s+of\s+cover", "policy_period"),
    (r"extension\s+period|extended\s+period|period\s+of\s+extension|extension\s+of\s+(?:the\s+)?policy", "extension_period"),
    (r"(?:extended\s+)?maintenance\s+period|maintenance\s+visits?", "maintenance_period"),
    (r"retro(?:active)?\s+date", "retroactive_date"),
    (r"discovery\s+period", "discovery_period"),
    (r"reporting\s+period", "reporting_period"),
    (r"break\s+period|break\s+in\s+(?:cover|insurance)", "break_period"),
    (r"(?:hot\s+|cold\s+)?testing(?:\s+period)?|test(?:ing)?\s+period|trial\s+run", None),
    (r"commissioning(?:\s+period)?", None),
    (r"storage(?:\s+period)?", None),
    (r"transit(?:\s+period)?", None),
    (r"indemnity\s+period", None),
    (r"effective\s+date|with\s+effect\s+from|w\.?\s?e\.?\s?f\.?", None),
]
_LABEL_RES = [(re.compile(r"\b(?:%s)\b" % rx, re.I), term) for rx, term in _TEMPORAL_LABELS]


def _label_near(t: str, s: int, e: int) -> Tuple[Optional[str], Optional[Term]]:
    best = None
    for rx, term in _LABEL_RES:
        for m in rx.finditer(t[max(0, s - 80):s]):
            d = s - (max(0, s - 80) + m.end())
            if best is None or d < best[0]:
                best = (d, m.group(0), term)
        m = rx.search(t[e:e + 40])
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), m.group(0), term)
    if best is None:
        return None, None
    raw, term = best[1], best[2]
    return raw, (O.term("temporal_trigger", term) if term else UnknownTerm(re.sub(r"\s+", " ", raw).strip()))


def scan_periods(text: str, dates: Optional[List[DateParse]] = None, order: Optional[str] = None) -> List[TemporalExpr]:
    """Ranges (X to Y), starts (w.e.f. X), ends (valid until Y) and durations
    (12 months from ..., including 30 days testing), each with the printed label
    near it. Which period applies to a claim is NOT decided here."""
    t = text or ""
    ds = dates if dates is not None else scan_dates(t, order)
    out: List[TemporalExpr] = []
    used = set()
    for i in range(len(ds) - 1):
        a, b = ds[i], ds[i + 1]
        if i in used:
            continue
        if _RANGE_JOIN.match(t[a.end:b.start]) and len(t[a.end:b.start]) <= 40:
            lab, trig = _label_near(t, a.start, b.end)
            out.append(TemporalExpr(raw=t[a.start:b.end], kind="range", start_date=a, end_date=b,
                                    label_raw=lab, trigger=trig, start=a.start, end=b.end))
            used.update((i, i + 1))
    for i, d in enumerate(ds):
        if i in used:
            continue
        lead = t[max(0, d.start - 40):d.start]
        for rx, kind in ((_START_LEAD, "start"), (_END_LEAD, "end")):
            m = rx.search(lead)
            if m:
                s = d.start - (len(lead) - m.start())
                lab, trig = _label_near(t, d.start, d.end)
                out.append(TemporalExpr(raw=t[s:d.end], kind=kind, start_date=d if kind == "start" else None,
                                        end_date=d if kind == "end" else None, label_raw=lab, trigger=trig,
                                        start=s, end=d.end))
                used.add(i)
                break
        else:
            lab, trig = _label_near(t, d.start, d.start)          # a labelled single date (retroactive date: X)
            if lab and t.rfind(lab, max(0, d.start - 80), d.start) >= 0:
                s = t.rfind(lab, max(0, d.start - 80), d.start)
                out.append(TemporalExpr(raw=t[s:d.end], kind="point", start_date=d, label_raw=lab, trigger=trig,
                                        start=s, end=d.end))
    for m in _DURATION.finditer(t):
        if any(d.start <= m.start() < d.end for d in ds):
            continue
        am = _ANCHOR.match(t[m.end():])
        anchor = am.group(1).strip() if am else None
        end = m.end() + (am.end() if am else 0)
        lab, trig = _label_near(t, m.start(), m.end())
        out.append(TemporalExpr(raw=t[m.start():end], kind="duration", duration_value=float(m.group(1)),
                                duration_unit=m.group(2), anchor_text=anchor, label_raw=lab, trigger=trig,
                                start=m.start(), end=end))
    return sorted(out, key=lambda x: x.start)


# ═════════════════════════════════════════════════════════════════════════════
# References
# ═════════════════════════════════════════════════════════════════════════════
_REF_RE = re.compile(
    r"\b(?:as\s+per|as\s+stated\s+in|as\s+mentioned\s+in|as\s+detailed\s+in|in\s+terms\s+of|refer(?:\s+to)?|see|vide)"
    r"\s+(?:the\s+)?(?P<target>(?:policy\s+)?wording|annexure|annex|appendix|attachment|schedule|memo(?:randum)?|"
    r"clause|endorsement|list|policy)"
    r"(?:\s*[-:.]?\s*(?:no\.?\s*)?(?P<id>\d{1,4}[A-Za-z]?\b|(?-i:[IVX]{1,4})\b|(?-i:[A-Z])\b|(?-i:[A-Z]{2,5})[\s-]?\d{1,4}\b))?",
    re.I)
_ATTACHED_RE = re.compile(r"\b(?:as\s+attached|attached\s+herewith|as\s+enclosed|enclosed\s+herewith)\b", re.I)
_TARGET_TYPE = {"memo": "memo", "memorandum": "memo", "clause": "clause", "endorsement": "clause"}


def scan_references(text: str) -> List[RefMention]:
    """'as per Annexure', 'refer Memo 6', 'see Schedule', 'as attached' — recognised,
    never resolved (resolution_status 'unresolved'; P4 looks the target up)."""
    t = text or ""
    out = []
    for m in _REF_RE.finditer(t):
        tgt = re.sub(r"\s+", " ", m.group("target")).lower()
        out.append(RefMention(raw=m.group(0), target_type=_TARGET_TYPE.get(tgt.split()[-1], "document"),
                              target_text=m.group("target") + ((" " + m.group("id")) if m.group("id") else ""),
                              target_id=None, start=m.start(), end=m.end()))
    for m in _ATTACHED_RE.finditer(t):
        out.append(RefMention(raw=m.group(0), target_type="document", target_text=m.group(0),
                              start=m.start(), end=m.end()))
    return sorted(out, key=lambda r: r.start)


# ═════════════════════════════════════════════════════════════════════════════
# Formulas
# ═════════════════════════════════════════════════════════════════════════════
_ABBR = re.compile(r"(?:\b(?:rs|re|no|nos|min|max|sub|subj|approx|viz|i\.e|e\.g|etc|sr|sl|co|ltd|pvt|w\.e\.f|"
                   r"[A-Za-z])|\d)$", re.I)
_STOP = (r"(?=\s*(?:,|;|\.(?:\s|$)|\bsubject\b|\bsub\b|\bsubj\b|\bmin\b|\bminimum\b|\bmax\b|\bmaximum\b|\bwhichever\b|"
         r"\bor\b|\bfor\b|\bper\b|\band\b|\bin\s+respect\b|\bin\s+the\s+aggregate\b|\bany\s+one\b|\beach\b|\bwith\b|"
         r"\bpayable\b|\bupto\b|\bup\s+to\b|\bbeing\b|\bis\b|\bshall\b|\bwill\b|\(|$))")
_BASE_AFTER_PCT = re.compile(r"^\s*of\s+(?:the\s+|a\s+|an\s+)?(?P<base>[A-Za-z][A-Za-z0-9&/'.\- ]*?)" + _STOP, re.I)
_BASE_AFTER_MULT = re.compile(r"^\s*(?:of\s+)?(?:the\s+|a\s+|an\s+)?(?P<base>[A-Za-z][A-Za-z0-9&/'.\- ]*?)" + _STOP, re.I)
_MINMAX = re.compile(r"\b(?P<w>min(?:imum)?|max(?:imum)?)\b\.?\s*(?:of\s+)?(?:(?:a|an|the)\s+)?", re.I)
_OPERAND_END = re.compile(r"(?=\s*(?:,|;|\.(?:\s|$)|\band\b|&|\bor\b|\bwhichever\b|\bmin(?:imum)?\b|\bmax(?:imum)?\b|"
                          r"\bfor\s+each\b|\bper\b|\beach\b|\bany\s+one\b|$))", re.I)
_MIN_OF = re.compile(r"\b(?:the\s+)?(?P<w>minimum|lower|lesser|maximum|higher|greater)\s+of\s+(?P<a>.+?)\s+and\s+"
                     r"(?P<b>.+?)(?=\s*(?:[,;]|\.\s|\.$|$))", re.I)
_WHICHEVER = re.compile(r"\bwhichever\s+is\s+(?P<w>higher|greater|more|lower|less|lesser)\b", re.I)


def split_clauses(text: str) -> List[Tuple[int, int]]:
    """Clause spans in whitespace-collapsed text: split on ';' and on '. ' that is not
    an abbreviation (Rs. / Min. / Sub. / No.) or a decimal point."""
    t = text or ""
    spans, s = [], 0
    for m in re.finditer(r";|\.(?=\s+\S)|\.$", t):
        if m.group(0) == "." and _ABBR.search(t[max(0, m.start() - 8):m.start()]):
            continue
        spans.append((s, m.end()))
        s = m.end()
    if s < len(t):
        spans.append((s, len(t)))
    return [(a, b) for a, b in spans if t[a:b].strip()]


def _words(s: str, n: int = 8) -> str:
    w = s.strip().split()
    return " ".join(w[:n]).strip(" ,.-:")


def _operand(clause: str, at: int, nums: List[ParsedNumber]):
    """(ParsedNumber | None, ref text | None) for the operand starting at `at`."""
    rest = clause[at:]
    em = _OPERAND_END.search(rest[1:])
    stop = at + 1 + em.start() if em else len(clause)
    inside = [n for n in nums if at <= n.start < max(stop, at + 1) or (n.start < at + 2 and n.end > at)]
    if inside:
        return inside[0], None
    ref = _words(clause[at:stop])
    return None, (ref or None)


def parse_formula(clause: str, offset: int = 0) -> Optional[Formula]:
    """A limit / excess / deductible expression as STRUCTURE, or None when the clause
    carries none. Nothing is computed here."""
    c = clause
    ds = scan_dates(c)
    nums = scan_numbers(c, whole=True, exclude=[(d.start, d.end) for d in ds])
    pct = next((n for n in nums if n.kind == "percentage"), None)
    mult = next((n for n in nums if n.kind == "multiplier"), None)
    f = Formula(raw_formula=c.strip(), start=offset + (len(c) - len(c.lstrip())), end=offset + len(c.rstrip()))
    found = False
    if pct is not None:
        f.percentage = pct.value
        m = _BASE_AFTER_PCT.match(c[pct.end:])
        if m and m.group("base").strip():
            f.base_ref = _words(m.group("base"))
            found = True
    if mult is not None and f.base_ref is None:
        f.multiplier = mult.value
        m = _BASE_AFTER_MULT.match(c[mult.end:])
        if m and m.group("base").strip():
            f.base_ref = _words(m.group("base"))
            found = True
    mo = _MIN_OF.search(c)
    if mo and not re.search(r"subject\s+to\s+(?:a\s+)?$|sub\.?\s+to\s+(?:a\s+)?$", c[:mo.start()], re.I) \
            and not re.match(r"\s*(?:min|max)", mo.group("b"), re.I):
        w = mo.group("w").lower()
        f.operator = "min_of" if w in ("minimum", "lower", "lesser") else "max_of"
        f.operands = [_words(mo.group("a"), 12), _words(mo.group("b"), 12)]
        found = True
    else:
        for m in _MINMAX.finditer(c):
            amt, ref = _operand(c, m.end(), nums)
            if re.match(r"min", m.group("w"), re.I):
                if f.minimum_amount is None and f.minimum_ref is None:
                    f.minimum_amount, f.minimum_ref = amt, (None if amt else ref)
                    found = found or bool(amt or ref)
            else:
                if f.maximum_amount is None and f.maximum_ref is None:
                    f.maximum_amount, f.maximum_ref = amt, (None if amt else ref)
                    found = found or bool(amt or ref)
    wm = _WHICHEVER.search(c)
    if wm:
        w = wm.group("w").lower()
        f.comparison_rule = "higher" if w in ("higher", "greater", "more") else "lower"
        parts = [p for p in re.split(r"\bor\b", c[:wm.start()], flags=re.I) if p.strip(" ,")]
        if len(parts) >= 2:
            f.operands = [_words(parts[-2], 12), _words(parts[-1], 12)]
            f.operator = "max_of" if f.comparison_rule == "higher" else "min_of"
        found = True
    if not found:
        return None
    if f.operator is None:
        f.operator = "percentage_of" if pct is not None else "multiple_of" if mult is not None else "amount"
    if f.operator in ("percentage_of", "multiple_of") and not f.base_ref:
        f.base_stated = False                  # '10% subject to minimum ...' — the base is not printed
    refs = [r for r in (f.base_ref, f.minimum_ref, f.maximum_ref) if r]
    for op in f.operands:
        if not scan_numbers(op, whole=True) and op not in refs:
            refs.append(op)
        else:
            sub = parse_formula(op)
            if sub and sub.base_ref and sub.base_ref not in refs:
                refs.append(sub.base_ref)
    f.references = refs
    if refs or not f.base_stated:
        f.resolution_status, f.reason_code = "unresolved", "FORMULA_BASE_UNRESOLVED"
    return f


def scan_formulas(text: str) -> List[Formula]:
    t = text or ""
    out = []
    for a, b in split_clauses(t):
        f = parse_formula(t[a:b], a)
        if f:
            out.append(f)
    return out


@dataclass
class Binding(_Rec):
    """A grounded amount bound to a formula reference (P4 / P6 supply these)."""
    normalized: str
    currency_code: Optional[str]
    grounding: str = C("grounding")


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9%]+", " ", (s or "").lower()).strip()


def evaluate_formula(f: Formula, bindings: Dict[str, object]) -> Formula:
    """A COPY of `f`, computed only when every reference is bound to exactly one
    grounded (verified / fuzzy) amount and every amount shares one explicit currency.
    Otherwise unresolved (FORMULA_BASE_UNRESOLVED), ambiguous, or CURRENCY_NOT_CONVERTED.
    A percentage minimum / maximum on a money result is not applied — unresolved."""
    g = Formula.from_dict(f.to_dict())
    table = {_key(k): v for k, v in (bindings or {}).items()}
    cur = set()

    def bound(ref: str):
        v = table.get(_key(ref))
        if v is None:
            return "missing"
        if isinstance(v, (list, tuple)):
            vals = {(b.normalized, b.currency_code) for b in v}
            if len(vals) != 1:
                return "ambiguous"
            v = v[0]
        if v.grounding not in ("verified", "fuzzy") or not v.currency_code:
            return "missing"
        cur.add(v.currency_code)
        return _dec(v.normalized)

    def money(n: Optional[ParsedNumber]):
        if n is None:
            return None
        if n.kind == "percentage" or n.normalized is None or not n.currency_code:
            return "missing"                        # a percentage, an ambiguous or an un-currencied amount
        cur.add(n.currency_code)
        return _dec(n.normalized)

    def operand_value(text: str):
        sub = parse_formula(text)
        if sub and sub.base_ref and (sub.percentage is not None or sub.multiplier is not None):
            b = bound(sub.base_ref)
            if not isinstance(b, Decimal):
                return b
            return b * _dec(str(sub.percentage)) / 100 if sub.percentage is not None else b * _dec(str(sub.multiplier))
        ns = scan_numbers(text, whole=True)
        if len(ns) == 1 and ns[0].kind in ("amount", "number"):
            return money(ns[0])
        return bound(text)

    def fail(status, code):
        g.resolution_status, g.reason_code, g.result, g.result_currency = status, code, None, None
        return g

    if g.operator in ("min_of", "max_of") and g.operands:
        vals = [operand_value(o) for o in g.operands]
    elif g.operator == "percentage_of" and g.base_ref:
        b = bound(g.base_ref)
        vals = [b * _dec(str(g.percentage)) / 100 if isinstance(b, Decimal) else b]
    elif g.operator == "multiple_of" and g.base_ref:
        b = bound(g.base_ref)
        vals = [b * _dec(str(g.multiplier)) if isinstance(b, Decimal) else b]
    else:
        return fail(g.resolution_status or "unresolved", "FORMULA_BASE_UNRESOLVED")
    lo = money(g.minimum_amount) if g.minimum_amount is not None else (bound(g.minimum_ref) if g.minimum_ref else None)
    hi = money(g.maximum_amount) if g.maximum_amount is not None else (bound(g.maximum_ref) if g.maximum_ref else None)
    everything = vals + [x for x in (lo, hi) if x is not None]
    if any(isinstance(x, str) and x == "ambiguous" for x in everything):
        return fail("ambiguous", "FORMULA_BASE_UNRESOLVED")
    if any(not isinstance(x, Decimal) for x in everything):
        return fail("unresolved", "FORMULA_BASE_UNRESOLVED")
    if len(cur) != 1:
        return fail("unresolved", "CURRENCY_NOT_CONVERTED" if len(cur) > 1 else "FORMULA_BASE_UNRESOLVED")
    r = vals[0] if len(vals) == 1 else (max(vals) if g.operator == "max_of" else min(vals))
    if lo is not None:
        r = max(r, lo)
    if hi is not None:
        r = min(r, hi)
    g.result, g.result_currency, g.resolution_status, g.reason_code = _fmt(r), cur.pop(), "resolved", None
    return g


# ═════════════════════════════════════════════════════════════════════════════
# Exchange rates (only as PRINTED; never looked up)
# ═════════════════════════════════════════════════════════════════════════════
_CUR = r"(?:rs\.?|inr|usd|us\s?\$|eur|gbp|jpy|₹|€|£|(?-i:[A-Z]{3}))"
_RATE_EQ = re.compile(r"(?<![\w.])(?:(?P<one>1(?:\.0+)?)\s*)?(?P<c1>%s)\s*(?P<one_b>1(?:\.0+)?)?\s*(?:=|equals|is\s+equal\s+to)\s*"
                      r"(?P<c2a>%s)?\s*(?P<n>\d[\d,]*(?:\.\d+)?)\s*(?P<c2b>%s)?" % (_CUR, _CUR, _CUR), re.I)
_RATE_PER = re.compile(r"(?:@|\bat\b|\brate\s+of\b)\s*(?P<c2a>%s)?\s*(?P<n>\d[\d,]*(?:\.\d+)?)\s*(?P<c2b>%s)?\s*"
                       r"(?:per|/|for\s+(?:one|1))\s*(?P<c1>%s)(?![A-Za-z])" % (_CUR, _CUR, _CUR), re.I)


def scan_exchange_rates(text: str) -> List[ExchangeRateExpr]:
    """'1 USD = 83.25 INR', 'USD 1 = INR 83.25', '@ Rs 83.25 per USD'. Both currencies
    must be explicit and different; an ambiguous marker never states a rate."""
    t = text or ""
    out = []
    for rx in (_RATE_EQ, _RATE_PER):
        for m in rx.finditer(t):
            if rx is _RATE_EQ and not (m.group("one") or m.group("one_b")):
                continue
            c1, _ = marker_code(m.group("c1"))
            c2, _ = marker_code(m.group("c2a") or m.group("c2b") or "")
            if not c1 or not c2 or c1 == c2:
                continue
            val, _, _, amb = parse_numeral(m.group("n"), decimal_hint=True)
            if val is None or amb or val <= 0:
                continue
            out.append(ExchangeRateExpr(raw=m.group(0).strip(), from_code=c1, to_code=c2, rate=_fmt(val),
                                        start=m.start(), end=m.end()))
    return sorted(out, key=lambda r: r.start)
