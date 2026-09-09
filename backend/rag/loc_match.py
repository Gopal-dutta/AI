"""loc_match.py — is this address the same place as that address?

Survey reports compare "Place Held At" (typed by hand into a JIR, OCR'd, often
abbreviated) with the "Risk Location as per Policy" (a full postal block from
the policy schedule). A substring test says "different" for every real case:
the two are never written the same way, and OCR flips a letter
("Agralas" vs "Agratas").

Deterministic scoring, no AI:
  - PIN code (6 digits) is the strongest identity signal an Indian address has.
  - Token overlap with fuzzy matching absorbs OCR noise and word-order changes.
  - Generic words (plant, survey, road, india, ltd, ...) carry no identity and
    are dropped so they cannot inflate the score.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import List, Set, Tuple

_PIN_RE = re.compile(r"\b(\d{6})\b")

# Words present in nearly every industrial address — they say nothing about
# WHICH place this is.
_STOP = {
    "the", "and", "at", "of", "in", "no", "nos", "near", "opp", "opposite",
    "plot", "survey", "revenue", "village", "taluka", "tehsil", "dist",
    "district", "post", "road", "street", "lane", "marg", "highway", "nh",
    "sh", "block", "sector", "phase", "unit", "plant", "site", "works",
    "factory", "premises", "campus", "estate", "industrial", "area", "zone",
    "gidc", "midc", "sipcot", "sez", "park", "building", "floor", "wing",
    "india", "bharat", "pvt", "private", "ltd", "limited", "llp", "co",
    "company", "corp", "inc", "mfg", "manufacturing", "energy", "solutions",
    "projects", "project", "infra", "infrastructure", "pin", "pincode",
}

_FUZZY_MIN = 0.84      # OCR letter flips ("agralas"/"agratas") still match
_TOKEN_MIN_LEN = 3


def _pins(s: str) -> Set[str]:
    return set(_PIN_RE.findall(str(s or "")))


def _tokens(s: str) -> List[str]:
    raw = re.split(r"[^a-z0-9]+", str(s or "").lower())
    out, seen = [], set()
    for t in raw:
        if len(t) < _TOKEN_MIN_LEN or t in _STOP or t.isdigit():
            continue
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _overlap(a: List[str], b: List[str]) -> float:
    """Fraction of the SHORTER token set that also appears in the longer one,
    allowing a fuzzy match per token."""
    if not a or not b:
        return 0.0
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    hits = 0
    for t in short:
        if t in long_:
            hits += 1
            continue
        if any(SequenceMatcher(None, t, u).ratio() >= _FUZZY_MIN for u in long_):
            hits += 1
    return hits / len(short)


def location_match(a: str, b: str) -> Tuple[bool, float, str]:
    """(same_place, score, reason). Empty input -> treated as same (no evidence
    of a difference; the report must not accuse a difference it cannot prove)."""
    if not str(a or "").strip() or not str(b or "").strip():
        return True, 1.0, "one side blank — no evidence of a different location"

    pa, pb = _pins(a), _pins(b)
    ta, tb = _tokens(a), _tokens(b)
    score = _overlap(ta, tb)

    if pa and pb:
        if pa & pb:
            # Same PIN plus any real name overlap = same place. A shared PIN
            # alone is already strong (a PIN covers one locality).
            if score >= 0.30 or not (ta and tb):
                return True, score, f"same PIN code {sorted(pa & pb)[0]} and matching locality names"
            return False, score, f"same PIN code but the locality names do not match (overlap {score:.0%})"
        if score < 0.55:
            return False, score, f"different PIN codes ({sorted(pa)[0]} vs {sorted(pb)[0]})"

    if score >= 0.60:
        return True, score, f"address components match ({score:.0%} overlap)"
    return False, score, f"address components differ (only {score:.0%} overlap)"


def is_same_location(a: str, b: str) -> bool:
    return location_match(a, b)[0]
