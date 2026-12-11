"""Deterministic value normalisation and comparison for evidence reconciliation.

Pure, offline, department-agnostic (Fire / Engineering / Marine / later MISC). It answers
"do these two readings state the same fact?" without ever rewriting a source:

* MONEY  -- 'Rs. 12,00,000', 'about 12 lakh', 'INR 12.0 lakh', '1,200,000', '1.2 crore' ...
  parsed into an amount with its approximation semantics; two readings are EQUAL,
  COMPATIBLE_APPROXIMATION (an 'about' figure within tolerance of another), DIFFERENT, or
  UNKNOWN. An exact figure is never made equal to an approximate one.
* TIME   -- '10 PM', '22:00', 'around 10:00 PM', 'approx 2200 hrs', '10:Pm' ... minutes of the day
  plus approximation / range / unknown meridiem. '22:00' vs '02:00' stays DIFFERENT.
* LOCATION -- premises / number / street / locality / city / state / PIN components;
  MATCH, COMPATIBLE_PARTIAL, MATERIAL_DIFFERENCE or INSUFFICIENT_DATA. A different PIN is
  never a MATCH; punctuation / abbreviation differences never a difference. No coverage
  decision is made here.
* DATE YEAR -- a date that agrees with the canonical date in day and month but not in year
  is a reviewable contradiction (source kept as written).
* PERSON / ROLE -- a name and a business role are separate facts with separate evidence;
  conflicting ownership-role evidence is named, never resolved.
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

EQUAL = "EQUAL"
COMPATIBLE = "COMPATIBLE_APPROXIMATION"
DIFFERENT = "DIFFERENT"
UNKNOWN = "UNKNOWN"


def ascii_digits(text: Any) -> str:
    """Every Unicode decimal digit (Devanagari, Gujarati, Bengali, Tamil ...) as 0-9."""
    out = []
    for ch in str(text or ""):
        if ch.isdigit() and not ("0" <= ch <= "9"):
            try:
                out.append(str(unicodedata.digit(ch)))
                continue
            except (TypeError, ValueError):
                pass
        out.append(ch)
    return "".join(out)


# ── MONEY ───────────────────────────────────────────────────────────────────
_APPROX_RE = re.compile(r"\b(?:about|approx(?:\.|imately|imate)?|around|nearly|roughly|almost|some|"
                        r"estimated|est\.?|circa|ca\.|in\s+the\s+region\s+of|appx\.?|apprx\.?)\b|~|±|"
                        r"लगभग|करीब|अंदाजे|આશરે|આસરે|અંદાજે|প্রায়", re.I)
_SCALE = {"lakh": Decimal(100000), "lakhs": Decimal(100000), "lac": Decimal(100000), "lacs": Decimal(100000),
          "l": Decimal(100000), "crore": Decimal(10000000), "crores": Decimal(10000000),
          "cr": Decimal(10000000), "thousand": Decimal(1000), "k": Decimal(1000),
          "million": Decimal(1000000), "mn": Decimal(1000000),
          "लाख": Decimal(100000), "करोड़": Decimal(10000000), "લાખ": Decimal(100000), "કરોડ": Decimal(10000000)}
_MONEY_RE = re.compile(
    r"(?P<cur>(?:Rs\.?|INR|₹|रु\.?|રૂ\.?)\s*)?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s*(?P<scale>lakhs?|lacs?|crores?|cr|thousand|million|mn|k|l|लाख|करोड़|લાખ|કરોડ)(?![A-Za-z]))?"
    r"(?:\s*(?:/-|only))?", re.I)
_RANGE_RE = re.compile(r"(?P<a>\d[\d,]*(?:\.\d+)?)\s*(?:-|–|to|and)\s*(?P<b>\d[\d,]*(?:\.\d+)?)\s*"
                       r"(?P<scale>lakhs?|lacs?|crores?|thousand)?", re.I)


def parse_money(text: Any) -> List[Dict[str, Any]]:
    """[{amount: Decimal, approximate, low, high, raw}] for every MONEY reading of `text`.
    A bare number counts only when it carries a currency marker or a monetary scale word
    (a count, a capacity or a year is never money)."""
    s = ascii_digits(text)
    out: List[Dict[str, Any]] = []
    for m in _RANGE_RE.finditer(s):
        sc = _SCALE.get(str(m.group("scale") or "").lower())
        if not sc and not re.search(r"(?:Rs\.?|INR|₹)\s*$", s[max(0, m.start() - 6):m.start()]):
            continue
        try:
            lo = Decimal(m.group("a").replace(",", "")) * (sc or 1)
            hi = Decimal(m.group("b").replace(",", "")) * (sc or 1)
        except InvalidOperation:
            continue
        if lo < hi:
            out.append({"amount": (lo + hi) / 2, "approximate": True, "low": lo, "high": hi, "raw": m.group(0)})
    for m in _MONEY_RE.finditer(s):
        if any(r["raw"] and m.group(0) in r["raw"] for r in out):
            continue
        scale = str(m.group("scale") or "")
        if not m.group("cur") and not scale:
            continue
        if scale.lower() in ("l", "k") and not m.group("cur"):
            continue                      # '5 l' / '3 k' without a currency is not money
        try:
            amt = Decimal(m.group("num").replace(",", "")) * _SCALE.get(scale.lower(), _SCALE.get(scale, Decimal(1)))
        except InvalidOperation:
            continue
        before = s[max(0, m.start() - 40):m.start()]
        approx = bool(_APPROX_RE.search(before[-25:])) or bool(scale and "." not in m.group("num")
                                                              and _APPROX_RE.search(before))
        out.append({"amount": amt, "approximate": approx, "low": None, "high": None, "raw": m.group(0).strip()})
    return out


def money_relation(a: Any, b: Any, tolerance: float = 0.05) -> str:
    """How two money readings relate. EQUAL: the same exact amount. COMPATIBLE_APPROXIMATION:
    an approximate / ranged reading that contains, or lies within `tolerance` of, the other
    -- never an exact equality. DIFFERENT otherwise; UNKNOWN when either side has no money."""
    ra = a if isinstance(a, dict) else (parse_money(a) or [None])[0]
    rb = b if isinstance(b, dict) else (parse_money(b) or [None])[0]
    if not ra or not rb:
        return UNKNOWN
    if ra["amount"] == rb["amount"] and not (ra["approximate"] or rb["approximate"]):
        return EQUAL
    for x, y in ((ra, rb), (rb, ra)):
        if x["low"] is not None and x["low"] <= y["amount"] <= x["high"]:
            return COMPATIBLE
    if ra["approximate"] or rb["approximate"]:
        hi = max(ra["amount"], rb["amount"])
        if hi and abs(ra["amount"] - rb["amount"]) / hi <= Decimal(str(tolerance)):
            return COMPATIBLE
    return DIFFERENT if ra["amount"] != rb["amount"] else COMPATIBLE


# ── TIME ────────────────────────────────────────────────────────────────────
_TIME_RE = re.compile(
    r"(?P<h>\d{1,2})(?:\s*[:.]\s*(?P<m>\d{2}))?\s*(?:hrs?|hours)?\s*"
    r"(?P<mer>a\.?\s?m\.?|p\.?\s?m\.?)?(?![\w])"
    r"|(?P<hh>[01]\d|2[0-3])(?P<mm>[0-5]\d)\s*(?:hrs?|hours)\b", re.I)
_NIGHT_RE = re.compile(r"\b(?:night|evening|midnight)\b|રાત્રી|રાત્રે|રાત|रात|सायं|શામ|સાંજ", re.I)
_MORNING_RE = re.compile(r"\b(?:morning|dawn|a\.?m\.?)\b|सुबह|સવાર", re.I)
_WORD_HOURS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
               "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}


def parse_time(text: Any) -> Optional[Dict[str, Any]]:
    """{minutes, approximate, meridiem_known, raw} for the FIRST clock time of `text`, or None.
    '10 PM' / '22:00' / 'about 10:00Pm' / '2200 hrs' / 'ten o'clock at night'. A bare '10:00'
    keeps meridiem_known False (it may be 10:00 or 22:00) unless night / morning words say."""
    s = ascii_digits(text)
    approx = bool(_APPROX_RE.search(s))
    m = re.search(r"\b(" + "|".join(_WORD_HOURS) + r")\s+o['’]?\s*clock\b", s, re.I)
    if m:
        h = _WORD_HOURS[m.group(1).lower()]
        night = bool(_NIGHT_RE.search(s))
        known = night or bool(_MORNING_RE.search(s))
        return {"minutes": ((h % 12) + (12 if night else 0)) * 60, "approximate": approx,
                "meridiem_known": known, "raw": m.group(0)}
    for m in _TIME_RE.finditer(s):
        if m.group("hh"):
            return {"minutes": int(m.group("hh")) * 60 + int(m.group("mm")), "approximate": approx,
                    "meridiem_known": True, "raw": m.group(0)}
        h = int(m.group("h"))
        mi = int(m.group("m") or 0)
        mer = re.sub(r"[^ap]", "", str(m.group("mer") or "").lower())
        part = re.match(r"\s*(?:o['’]?\s*clock\s*)?(?:at|in\s+the)\s+(night|evening|morning)\b", s[m.end():], re.I)
        if part and 1 <= h <= 12 and not m.group("m"):
            # '10 at night' / '6 in the morning': a clock hour with its part of the day
            hh = (h % 12) + (12 if part.group(1).lower() in ("night", "evening") else 0)
            return {"minutes": hh * 60, "approximate": approx, "meridiem_known": True,
                    "raw": m.group(0) + part.group(0)}
        if not (m.group("m") or mer or re.search(r"hrs?|hours", m.group(0), re.I)):
            continue                      # a bare number is no time
        if h > 23 or mi > 59:
            continue
        # a date fragment ('21/10') or a part of a longer number is no time
        if re.match(r"\s*[/-]\s*\d", s[m.end():m.end() + 3]) or re.search(r"[/-]\s*$", s[max(0, m.start() - 2):m.start()]):
            continue
        if mer:
            h = (h % 12) + (12 if mer == "p" else 0)
            return {"minutes": h * 60 + mi, "approximate": approx, "meridiem_known": True, "raw": m.group(0)}
        if h > 12 or h == 0:
            return {"minutes": h * 60 + mi, "approximate": approx, "meridiem_known": True, "raw": m.group(0)}
        night = bool(_NIGHT_RE.search(s))
        if night or _MORNING_RE.search(s):
            h = (h % 12) + (12 if night else 0)
            return {"minutes": h * 60 + mi, "approximate": approx, "meridiem_known": True, "raw": m.group(0)}
        return {"minutes": h * 60 + mi, "approximate": approx, "meridiem_known": False, "raw": m.group(0)}
    return None


def time_relation(a: Any, b: Any, tolerance_min: int = 30) -> str:
    """EQUAL (same minute, both exact), COMPATIBLE_APPROXIMATION (an approximate reading
    within `tolerance_min`, or an unknown meridiem one interpretation of which agrees),
    DIFFERENT, UNKNOWN. No precision is invented: '10 PM' and '10:05 PM' are compatible only
    when one of them is approximate or carries no minutes."""
    ta = a if isinstance(a, dict) else parse_time(a)
    tb = b if isinstance(b, dict) else parse_time(b)
    if not ta or not tb:
        return UNKNOWN

    def cands(t):
        return [t["minutes"]] if t["meridiem_known"] else [t["minutes"] % 720, t["minutes"] % 720 + 720]

    best = min(min(abs(x - y), 1440 - abs(x - y)) for x in cands(ta) for y in cands(tb))
    if best == 0:
        return EQUAL if (ta["meridiem_known"] and tb["meridiem_known"]
                         and not (ta["approximate"] or tb["approximate"])) else COMPATIBLE
    coarse = any(re.fullmatch(r"\d{1,2}\s*(?:[ap]\.?\s?m\.?)?", str(t["raw"]).strip(), re.I) for t in (ta, tb))
    if (ta["approximate"] or tb["approximate"] or coarse) and best <= tolerance_min:
        return COMPATIBLE
    return DIFFERENT


# ── LOCATION ────────────────────────────────────────────────────────────────
MATCH = "MATCH"
PARTIAL = "COMPATIBLE_PARTIAL"
MATERIAL = "MATERIAL_DIFFERENCE"
INSUFFICIENT = "INSUFFICIENT_DATA"
_PIN_RE = re.compile(r"(?<!\d)(\d{3})\s?(\d{3})(?!\d)")
_ABBR = {"opp": "opposite", "opp.": "opposite", "rd": "road", "st": "street", "nr": "near", "b/h": "behind",
         "bh": "behind", "dist": "district", "tal": "taluka", "ta": "taluka", "vill": "village", "po": "post",
         "ahmadabad": "ahmedabad", "no": "number", "plot": "plot"}
_LOC_STOP = {"the", "and", "of", "at", "in", "near", "opposite", "behind", "beside", "number", "road", "street",
             "lane", "marg", "pin", "pincode", "india", "gujarat", "state", "district", "taluka", "post",
             "village", "city", "m/s", "ms"}
_STATES = {"gujarat", "maharashtra", "rajasthan", "delhi", "karnataka", "tamil", "nadu", "kerala", "punjab",
           "haryana", "bihar", "odisha", "orissa", "assam", "telangana", "andhra", "pradesh", "uttar", "madhya",
           "bengal", "west", "goa", "jharkhand", "chhattisgarh", "uttarakhand", "himachal", "jammu", "kashmir"}


def _loc_tokens(s: str) -> List[str]:
    s = ascii_digits(s).lower().replace("&", " ")
    out = []
    for t in re.findall(r"[a-z0-9/]+", s):
        t = _ABBR.get(t, t)
        for p in re.split(r"/", t):
            if p and p not in _LOC_STOP and not re.fullmatch(r"\d{6}", p):
                out.append(p)
    return out


def parse_location(text: Any) -> Dict[str, Any]:
    """{pin, numbers, words, state} of an address reading (components, never a guess)."""
    s = ascii_digits(text)
    pins = {a + b for a, b in _PIN_RE.findall(s) if (a + b)[0] in "123456789"}
    toks = _loc_tokens(s)
    nums = {t for t in toks if any(c.isdigit() for c in t) and not re.fullmatch(r"\d{6}", t)}
    words = [t for t in toks if not any(c.isdigit() for c in t) and len(t) >= 3]
    # a concatenated reading ('shreeram krupa' vs 'shree ram krupa') compares as one word too
    return {"pin": pins, "numbers": nums, "words": words, "state": {w for w in words if w in _STATES}}


def _word_eq(a: str, b: str) -> bool:
    if a == b:
        return True
    from difflib import SequenceMatcher
    return min(len(a), len(b)) >= 5 and a[0] == b[0] and SequenceMatcher(None, a, b).ratio() >= 0.84


def compare_locations(a: Any, b: Any, others: Iterable[Any] = ()) -> Dict[str, Any]:
    """{status, reasons, pins}: the EVIDENCE comparison of two readings of a location (and
    `others`: further readings of the SAME premises, whose PIN counts against either side).
    MATCH -- the shared components agree and no PIN differs; COMPATIBLE_PARTIAL -- one side
    is less specific (the other's words contain it) and nothing differs; MATERIAL_DIFFERENCE
    -- a PIN differs, or the named premises / locality differ; INSUFFICIENT_DATA -- a side is
    blank or names too little. Never a coverage decision."""
    pa, pb = parse_location(a), parse_location(b)
    if not (pa["words"] or pa["pin"]) or not (pb["words"] or pb["pin"]):
        return {"status": INSUFFICIENT, "reasons": ["a reading is blank"], "pins": []}
    reasons: List[str] = []
    pins = sorted(pa["pin"] | pb["pin"])
    other_pins = set()
    for o in others or ():
        po = parse_location(o)
        wa = set(pa["words"]) | set(pb["words"])
        if po["pin"] and sum(1 for w in po["words"] if any(_word_eq(w, x) for x in wa)) >= 2:
            other_pins |= po["pin"]
    if pa["pin"] and pb["pin"] and not pa["pin"] & pb["pin"]:
        return {"status": MATERIAL, "reasons": ["PIN %s vs %s" % ("/".join(sorted(pa["pin"])), "/".join(sorted(pb["pin"])))],
                "pins": pins}
    known = pa["pin"] | pb["pin"]
    if known and other_pins and not known <= other_pins and (other_pins - known):
        return {"status": MATERIAL, "reasons": ["PIN %s in one reading, %s in another record of the same premises"
                                                % ("/".join(sorted(known)), "/".join(sorted(other_pins - known)))],
                "pins": sorted(known | other_pins)}
    if pa["state"] and pb["state"] and not pa["state"] & pb["state"]:
        return {"status": MATERIAL, "reasons": ["state differs"], "pins": pins}
    joined_a, joined_b = "".join(pa["words"]), "".join(pb["words"])
    hit_a = [w for w in pa["words"] if any(_word_eq(w, x) for x in pb["words"]) or w in joined_b]
    hit_b = [w for w in pb["words"] if any(_word_eq(w, x) for x in pa["words"]) or w in joined_a]
    ra = len(hit_a) / max(1, len(pa["words"]))
    rb = len(hit_b) / max(1, len(pb["words"]))
    if pa["numbers"] and pb["numbers"] and (pa["numbers"] - pb["numbers"]) and (pb["numbers"] - pa["numbers"]):
        reasons.append("premises numbers differ")
        return {"status": MATERIAL, "reasons": reasons, "pins": pins}
    # the same premises number on both sides identifies the premises; a reading that only omits a
    # district / state / PIN is the same place stated more briefly, never a difference
    same_number = bool(pa["numbers"] & pb["numbers"])
    if min(ra, rb) >= 0.75 or (max(ra, rb) >= 0.75 and same_number):
        if not same_number and (pa["numbers"] or pb["numbers"]):
            return {"status": PARTIAL, "reasons": ["only one reading names the premises number"], "pins": pins}
        if not same_number and not (pa["pin"] and pb["pin"]) and known:
            return {"status": PARTIAL, "reasons": ["one reading carries no PIN"], "pins": pins}
        return {"status": MATCH, "reasons": ["components agree"], "pins": pins}
    if max(ra, rb) >= 0.75:
        return {"status": PARTIAL, "reasons": ["one reading is less specific"], "pins": pins}
    if max(len(pa["words"]), len(pb["words"])) < 2:
        return {"status": INSUFFICIENT, "reasons": ["too few components"], "pins": pins}
    return {"status": MATERIAL, "reasons": ["named components differ"], "pins": pins}


# ── DATE / YEAR ─────────────────────────────────────────────────────────────
_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{4}|\d{2})(?!\d)")


def dates_written(text: Any) -> List[Tuple[int, int, int, str]]:
    """(day, month, year, as written) for every d/m/y date of `text` (any digit script)."""
    out = []
    for m in _DATE_RE.finditer(ascii_digits(text)):
        d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
        y = int(y) if len(y) == 4 else 2000 + int(y)
        if 1 <= d <= 31 and 1 <= mo <= 12:
            out.append((d, mo, y, m.group(0)))
    return out


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                         "nov", "dec"), 1)}


def parse_date(text: Any) -> Optional[Tuple[int, int, int]]:
    """(day, month, year) of the first date in `text`: d/m/y (any digit script), ISO
    yyyy-mm-dd, '20 Oct 2026', 'October 20, 2026'; None otherwise."""
    s = ascii_digits(text)
    m = re.search(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", s)
    if m:
        return int(m.group(3)), int(m.group(2)), int(m.group(1))
    d = dates_written(s)
    if d:
        return d[0][:3]
    m = re.search(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})(?!\d)", s)
    if m and m.group(2)[:3].lower() in _MONTHS:
        return int(m.group(1)), _MONTHS[m.group(2)[:3].lower()], int(m.group(3))
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)", s)
    if m and m.group(1)[:3].lower() in _MONTHS:
        return int(m.group(2)), _MONTHS[m.group(1)[:3].lower()], int(m.group(3))
    return None


def year_conflicts(passages: Iterable[Tuple[str, Any, str]], canonical: Any) -> List[Dict[str, Any]]:
    """[{document, page, written, canonical_year}] -- a date written in a document that agrees
    with the canonical date's day and month (or the day after: an intimation) but not its year.
    The source text is never rewritten; a year more than one year away is a different date."""
    can = parse_date(canonical)
    if not can:
        return []
    d0, m0, y0 = can
    out, seen = [], set()
    for doc, page, text in passages or ():
        for d, mo, y, raw in dates_written(text):
            if mo == m0 and d in (d0, d0 + 1) and y != y0 and abs(y - y0) == 1:
                key = (doc, raw)
                if key not in seen:
                    seen.add(key)
                    out.append({"document": doc, "page": page, "written": raw, "canonical_year": y0})
    return out


# ── PERSON / ROLE ───────────────────────────────────────────────────────────
OWNER_ROLES = ("proprietor", "proprietress", "owner", "partner", "director", "managing director")
_OWNER_RE = re.compile(r"\b(?:sole\s+)?(?:proprietor|proprietress|proprietorship|owner|partner|director)\b", re.I)
_NON_OWNER_RE = re.compile(
    r"\b(?:son|daughter|wife|husband|brother|father|mother|relative)\s+of\s+(?:the\s+)?(?:owner|proprietor)\b|"
    r"\b(?:employee|manager|supervisor|accountant|staff|worker|operator|representative|agent|"
    r"authori[sz]ed\s+(?:person|signatory))\b", re.I)
_OWNED_BY_OTHER_RE = re.compile(r"\b(?:owned|run|held)\s+by\s+(?:my|our)\s+(?P<who>father|mother|brother|uncle|"
                                r"husband|wife|son|daughter|family|partner)\b", re.I)
_LABELLED_OWNER_RE = re.compile(r"(?im)\b(?:name\s+of\s+(?:the\s+)?)?(?:proprietor|owner|partner)(?:'s)?(?:\s+name)?"
                                r"\s*[:\-|]\s*(?P<name>[A-Z][A-Za-z.]+(?:\s+[A-Z][A-Za-z.]+){0,3})")


def _name_words(n: str) -> set:
    return {w.lower() for w in re.findall(r"[A-Za-z]{3,}", str(n or ""))} - {"shri", "smt", "mr", "mrs", "ms", "the"}


def same_person(a: str, b: str) -> bool:
    """Two name readings name the same person: every word of the shorter one in the longer
    (an OCR variant allowed), and at least two words when both carry two."""
    wa, wb = _name_words(a), _name_words(b)
    if not wa or not wb:
        return False
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    hits = sum(1 for w in short if any(_word_eq(w, x) for x in long_))
    return hits == len(short) and (hits >= 2 or len(short) == 1 == len(long_))


def person_role_conflicts(name: str, role: str, texts: Iterable[Tuple[str, str]]) -> List[Dict[str, str]]:
    """[{document, evidence, kind}] of records contradicting that `name` holds the OWNERSHIP
    role `role` (proprietor / owner / partner / director). A record contradicts when it names
    a DIFFERENT person in that role, states the person's relation as a non-owner beside their
    name, or carries the person's own words that the business is owned by someone else. A
    non-ownership role is never checked here (nothing is inferred from proximity)."""
    if not (name and role and _OWNER_RE.search(role)):
        return []
    out: List[Dict[str, str]] = []
    first = sorted(_name_words(name), key=len)[-1:] or []
    for doc, text in texts or ():
        t = str(text or "")
        for m in _LABELLED_OWNER_RE.finditer(t):
            if not same_person(m.group("name"), name) and not (_name_words(m.group("name")) & _name_words(name)
                                                                and len(_name_words(m.group("name"))) == 1):
                out.append({"document": doc, "evidence": m.group(0).strip()[:160], "kind": "other_person_in_role"})
        for m in _OWNED_BY_OTHER_RE.finditer(t):
            out.append({"document": doc, "evidence": m.group(0)[:160], "kind": "owned_by_another"})
        for w in first:
            for m in re.finditer(r"\b%s\b[^\n]{0,60}" % re.escape(w), t, re.I):
                if _NON_OWNER_RE.search(m.group(0)) and not _OWNER_RE.search(
                        re.sub(r"\b(?:son|daughter|wife|husband|brother|father|mother|relative)\s+of\s+(?:the\s+)?"
                               r"(?:owner|proprietor)\b", "", m.group(0), flags=re.I)):
                    out.append({"document": doc, "evidence": m.group(0).strip()[:160], "kind": "non_owner_relation"})
    dedup, seen = [], set()
    for x in out:
        k = (x["document"], x["kind"], x["evidence"])
        if k not in seen:
            seen.add(k)
            dedup.append(x)
    return dedup


if __name__ == "__main__":
    assert money_relation("Rs. 12,00,000", "about 12 lakh") == COMPATIBLE
    assert money_relation("₹12,00,000", "Rs. 1,200,000") == EQUAL
    assert money_relation("about ₹12 lakh", "Rs. 12,18,450") == COMPATIBLE
    assert money_relation("Rs. 12,00,000", "Rs. 12,18,450") == DIFFERENT
    assert money_relation("about 12 lakh", "about 20 lakh") == DIFFERENT
    assert time_relation("10 PM", "22:00") == EQUAL
    assert time_relation("around 10:00 PM", "approximately 2200 hrs") == COMPATIBLE
    assert time_relation("22:00", "02:00") == DIFFERENT
    assert compare_locations("Plot 4, Lake Road, Pune 411001", "Plot 4 Lake Rd Pune 411002")["status"] == MATERIAL
    print("ok")
