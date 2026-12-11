"""Canonical entity reconciliation for high-value identity readings.

Pure and deterministic. An entity (insured / insurer / premises / vendor / authority / asset
make-model / a reference) is read by several sources of different weight: the case record,
a digital policy, a registration certificate, a typed letter, a handwriting transcription.
A low-confidence reading that is an OCR VARIANT of a better-supported canonical reading
('ABC lndustries' for 'ABC Industries', 'Madhvi' for 'Madhavi') never overwrites it: the
canonical value is used, the variant stays in provenance as review evidence.

Never unrestricted fuzzy matching:
* the two readings must have the same number of CORE tokens (legal-form words and
  punctuation removed), so 'ABC Industries' is never 'ABC Industrial Services';
* exactly ONE core token may differ, and only as an OCR variant: identical after OCR
  confusable folding (l/I/1, O/0, rn/m, vv/w ...), or a short edit inside the word that
  keeps its first two letters and its last letter ('Industries' / 'Industrial' differ in
  their ending -- a different word, never a variant);
* digits never vary (a number is identity);
* the canonical side must be supported by at least one STRONGER source than the variant,
  and two strong sources that disagree with each other make the entity AMBIGUOUS -- fail
  closed (no canonical value; both kept for review).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# source weights: higher = more authoritative for an identity reading
WEIGHTS = {"api": 5, "manual": 6, "policy_digital": 4, "registration": 4, "digital": 3,
           "typed": 2, "ocr_print": 2, "ocr": 1, "ocr_handwriting": 1, "unknown": 1}
_LEGAL = {"pvt", "private", "ltd", "limited", "llp", "inc", "co", "company", "corp", "corporation",
          "m/s", "ms", "messrs", "the", "and", "&", "plc", "opc"}
_CONFUSE = (("rn", "m"), ("vv", "w"), ("cl", "d"), ("ii", "u"), ("l", "i"), ("1", "i"), ("|", "i"),
            ("0", "o"), ("5", "s"), ("8", "b"))


def core_tokens(value: Any) -> List[str]:
    """The identity words of a reading: lower-cased, punctuation and legal-form words out."""
    s = re.sub(r"^\s*m/s\.?\s*", "", str(value or "").split("\n")[0], flags=re.I)
    toks = re.findall(r"[A-Za-z0-9|]+", s.replace("&", " "))
    return [t.lower() for t in toks if t.lower() not in _LEGAL]


def _fold(w: str) -> str:
    w = w.lower()
    for a, b in _CONFUSE:
        w = w.replace(a, b)
    return w


def ocr_variant(a: str, b: str) -> bool:
    """One word read two ways by OCR (never two different words). Digits never vary."""
    a, b = str(a or "").lower(), str(b or "").lower()
    if a == b:
        return True
    if re.search(r"\d", a + b) and re.sub(r"\D", "", a) != re.sub(r"\D", "", b):
        return False
    if _fold(a) == _fold(b):
        return True
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 2:
        return False
    # same opening and the same last letter: a misread INSIDE the word, never another ending
    if a[:2] != b[:2] or a[-1] != b[-1]:
        return False
    # a pure insertion of 2+ letters inside the word is a different word ('Exports' / 'Exporters',
    # 'Trade' / 'Traders'), never a misreading: OCR substitutes and splits, it does not add morphemes
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    j = 0
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    ra, rb = a[i:len(a) - j], b[i:len(b) - j]
    if (not ra or not rb) and abs(len(ra) - len(rb)) >= 2:
        return False
    ops = [o for o in SequenceMatcher(None, a, b).get_opcodes() if o[0] != "equal"]
    changed = sum(max(i2 - i1, j2 - j1) for _, i1, i2, j1, j2 in ops)
    return changed <= (1 if min(len(a), len(b)) < 6 else 2)


def variant_of(reading: Any, canonical: Any) -> Optional[Tuple[str, str]]:
    """(misread word, canonical word) when `reading` differs from `canonical` in exactly ONE
    core token and that token is an OCR variant; None when equal, not comparable, or a
    different entity."""
    ta, tb = core_tokens(reading), core_tokens(canonical)
    if not ta or len(ta) != len(tb):
        return None
    diff = [(x, y) for x, y in zip(ta, tb) if x != y]
    if len(diff) != 1:
        return None
    x, y = diff[0]
    return (x, y) if ocr_variant(x, y) else None


def same_entity(a: Any, b: Any) -> bool:
    """Equal after normalisation (legal form / punctuation / case), or one OCR variant apart."""
    ta, tb = core_tokens(a), core_tokens(b)
    return bool(ta) and (ta == tb or variant_of(a, b) is not None)


def resolve(candidates: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """candidates: [{value, source, weight? | kind?}] for ONE entity.
    -> {status: RESOLVED | AMBIGUOUS | SINGLE | NONE, canonical, support: [sources],
        variants: [{value, source, misread, canonical_word}], conflicts: [values]}.
    Groups readings that are the same entity; the canonical group is the one with the
    greatest total weight whose best source outweighs every variant's. Two groups that are
    NOT the same entity and both carry a strong source (weight >= 3) are AMBIGUOUS."""
    cands = [dict(c, weight=c.get("weight") or WEIGHTS.get(str(c.get("kind") or "unknown"), 1))
             for c in candidates or () if str(c.get("value") or "").strip() and core_tokens(c.get("value"))]
    if not cands:
        return {"status": "NONE", "canonical": "", "support": [], "variants": [], "conflicts": []}
    groups: List[List[Dict[str, Any]]] = []
    for c in cands:                                        # exact (normalised) groups first
        for g in groups:
            if core_tokens(g[0]["value"]) == core_tokens(c["value"]):
                g.append(c)
                break
        else:
            groups.append([c])
    groups.sort(key=lambda g: (-sum(x["weight"] for x in g), -max(x["weight"] for x in g)))
    top = groups[0]
    variants, conflicts = [], []
    for g in groups[1:]:
        v = variant_of(g[0]["value"], top[0]["value"])
        if v and max(x["weight"] for x in g) < max(x["weight"] for x in top):
            variants += [{"value": x["value"], "source": x.get("source"), "misread": v[0],
                          "canonical_word": v[1]} for x in g]
        else:
            conflicts.append(g)
    strong_conflict = [g for g in conflicts if max(x["weight"] for x in g) >= 3]
    if strong_conflict and max(x["weight"] for x in top) >= 3:
        return {"status": "AMBIGUOUS", "canonical": "", "support": [x.get("source") for x in top],
                "variants": variants, "conflicts": [g[0]["value"] for g in [top] + strong_conflict]}
    status = "RESOLVED" if (variants or len(top) > 1 or len(groups) == 1) else "SINGLE"
    return {"status": status, "canonical": top[0]["value"], "support": [x.get("source") for x in top],
            "variants": variants, "conflicts": [g[0]["value"] for g in conflicts]}


def canonicalize_text(text: str, misreadings: Iterable[Tuple[str, str]],
                      context_words: Iterable[str] = ()) -> Tuple[str, List[Dict[str, str]]]:
    """Replace each misread word with its canonical word in `text`, case-preserving, at word
    boundaries -- only where the misread word stands beside one of `context_words` (the rest
    of the entity's name, so an unrelated word that happens to be spelled alike is never
    touched). -> (text, [{misread, canonical, at}])."""
    out, changes = str(text or ""), []
    ctx = [c for c in context_words if c]
    for bad, good in misreadings or ():
        if not bad or not good or bad.lower() == good.lower():
            continue
        if ctx:
            alt = "|".join(re.escape(c) for c in ctx)
            rx = re.compile(r"\b(%s)\b(?=[\s,.\-\"'“”]{0,4}(?:%s)\b)|(?<=\b(?:%s))([\s,.\-\"'“”]{0,4})\b(%s)\b"
                            % (re.escape(bad), alt, alt, re.escape(bad)), re.I)
        else:
            rx = re.compile(r"\b(%s)\b" % re.escape(bad), re.I)

        def _case(src: str) -> str:
            return good.upper() if src.isupper() else (good[:1].upper() + good[1:]) if src[:1].isupper() else good

        def _sub(m: "re.Match") -> str:
            if m.lastindex and m.group(1):
                changes.append({"misread": m.group(1), "canonical": _case(m.group(1)), "at": m.group(0)[:60]})
                return _case(m.group(1))
            changes.append({"misread": m.group(3), "canonical": _case(m.group(3)), "at": m.group(0)[:60]})
            return m.group(2) + _case(m.group(3))
        out = rx.sub(_sub, out)
    return out, changes


if __name__ == "__main__":
    assert same_entity("ABC Industries Pvt Ltd", "ABC Industries Pvt. Ltd.")
    assert variant_of("ABC lndustries Pvt Ltd", "ABC Industries Pvt Ltd") == ("lndustries", "industries")
    assert not same_entity("ABC Industries", "ABC Industrial Services")
    assert not same_entity("ABC Industries", "ABC Industrial")
    r = resolve([{"value": "ABC Industries Pvt Ltd", "kind": "policy_digital", "source": "policy"},
                 {"value": "ABC Industries Pvt. Ltd.", "kind": "registration", "source": "gst"},
                 {"value": "ABC Industries Pvt Ltd", "kind": "api", "source": "api"},
                 {"value": "ABC lndustries Pvt Ltd", "kind": "ocr_handwriting", "source": "jir"}])
    assert r["status"] == "RESOLVED" and r["variants"][0]["misread"] == "lndustries", r
    print("ok")
