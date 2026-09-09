"""
clause_catalogue.py — the global clause reference catalogue (P6).

Before this module there was NO catalogue anywhere in the repository: every
clause, warranty, condition and exclusion printed in a report was whatever
wording the AI pulled out of that one policy. Two policies naming the same
market clause produced two different strings, and nothing could say "this is
the 50:50 Clause" as opposed to "some text that mentions 50:50".

What this does
--------------
DOCUMENT -> extract candidate (doc_repo.extract_policy_structure)
         -> normalize (_norm)
         -> compare against the catalogue (match_clause)
         -> exact/strong match  => the catalogue's canonical name is used
         -> anything weaker     => stays a CANDIDATE for the surveyor to review

Deliberate design decisions
---------------------------
* Matching is `difflib.SequenceMatcher` over normalized names plus exact code
  and alias equality — stdlib, no new dependency, no embedding call per clause.
  Embeddings are available (rag/embedding_factory) but a clause name is a short
  title, not a paragraph; if measured recall ever proves this too weak, swap
  `_ratio` for a cached embedding cosine and nothing else changes.
* A fuzzy ratio ALONE never auto-accepts. An automatic match needs an exact
  normalized name, an exact alias, an exact code, or a high ratio *backed by* a
  matching code. This is the deterministic safeguard against the failure the
  spec calls out: inventing a catalogue entry because wording looks similar.
* The catalogue file is data, not code: `backend/data/clause_catalogue.json`.
  Add the firm's full ~352-clause reference there and nothing here changes.
* The report prints `name` only. The full record (wording, consideration,
  admissibility, metadata) stays in the catalogue and is returned by
  `get_clause` for anyone who needs it.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

_CATALOGUE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "clause_catalogue.json")

# An automatic match needs one of these. A ratio on its own is never enough.
_EXACT = 1.0
_STRONG_RATIO = float(os.getenv("CLAUSE_MATCH_STRONG", "0.92"))
# Below strong but worth showing the surveyor as "did you mean".
_SUGGEST_RATIO = float(os.getenv("CLAUSE_MATCH_SUGGEST", "0.72"))

_cache: Optional[List[Dict[str, Any]]] = None
_by_norm: Dict[str, Dict[str, Any]] = {}
_by_code: Dict[str, Dict[str, Any]] = {}


def _norm(s: Any) -> str:
    """Catalogue-grade normalization: case, punctuation and the filler words a
    policy sprinkles through clause titles all collapse away, so
    'Clause: 50/50 (Fifty-Fifty)' and '50:50 clause' compare equal."""
    t = str(s or "").lower()
    t = re.sub(r"[‐-―]", "-", t)          # unicode dashes
    t = re.sub(r"\b(?:clause|endorsement|warranty|condition|exclusion|cover)s?\b", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _norm_code(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def load_catalogue(force: bool = False) -> List[Dict[str, Any]]:
    """Read the catalogue JSON once per process. A missing or broken file is
    not an error — matching simply degrades to 'everything is a candidate',
    which is the same behaviour the system had before this module existed."""
    global _cache, _by_norm, _by_code
    if _cache is not None and not force:
        return _cache
    entries: List[Dict[str, Any]] = []
    try:
        with open(_CATALOGUE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        raw = data.get("clauses") if isinstance(data, dict) else data
        for e in raw or []:
            if isinstance(e, dict) and str(e.get("name") or "").strip():
                entries.append(e)
    except FileNotFoundError:
        log.info("clause catalogue not present at %s — every clause stays a "
                 "review candidate", _CATALOGUE_PATH)
    except Exception as e:
        log.warning("clause catalogue unreadable (%s) — treating as empty", e)

    _by_norm, _by_code = {}, {}
    for e in entries:
        _by_norm[_norm(e.get("name"))] = e
        for a in e.get("aliases") or []:
            _by_norm.setdefault(_norm(a), e)
        c = _norm_code(e.get("code"))
        if c:
            _by_code[c] = e
    _cache = entries
    log.info("clause catalogue loaded: %d entries", len(entries))
    return _cache


def get_clause(name_or_code: str) -> Optional[Dict[str, Any]]:
    """Full catalogue record — wording, consideration, admissibility, metadata.
    The report shows only `name`; this is how the rest is reached."""
    load_catalogue()
    return _by_norm.get(_norm(name_or_code)) or _by_code.get(_norm_code(name_or_code))


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def match_clause(name: str, code: str = "") -> Tuple[Optional[Dict[str, Any]], float, str]:
    """Match one extracted clause against the catalogue.

    Returns (entry_or_None, score, status) where status is one of:
      "exact"     — normalized name or alias is identical, or the code is
      "strong"    — high similarity AND the endorsement code agrees
      "candidate" — close enough to suggest, never close enough to assume
      "unmatched" — nothing in the catalogue resembles it
    Only "exact" and "strong" may be auto-applied. Everything else goes to the
    surveyor's review list; the system never promotes a guess to a fact.
    """
    load_catalogue()
    n, c = _norm(name), _norm_code(code)
    if not n and not c:
        return None, 0.0, "unmatched"

    if n and n in _by_norm:
        return _by_norm[n], _EXACT, "exact"
    if c and c in _by_code:
        return _by_code[c], _EXACT, "exact"

    best, best_score = None, 0.0
    for key, entry in _by_norm.items():
        r = _ratio(n, key)
        if r > best_score:
            best, best_score = entry, r

    if best is None or best_score < _SUGGEST_RATIO:
        return None, best_score, "unmatched"
    # Similar wording alone is NOT proof. Promote to an automatic match only
    # when the endorsement code corroborates it.
    if best_score >= _STRONG_RATIO and c and _norm_code(best.get("code")) == c:
        return best, best_score, "strong"
    return best, best_score, "candidate"


def classify_items(items: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]],
                                                         List[Dict[str, Any]]]:
    """Split extracted policy items into (matched, candidates).

    `matched` rows get the catalogue's canonical name so two policies wording
    the same market clause differently still print the same line. `candidates`
    keep the document's own wording plus the best suggestion, and are handed to
    the UI for the surveyor to accept or ignore. Nothing is dropped either way.
    """
    matched: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []
    for r in items or []:
        if not isinstance(r, dict):
            continue
        name = str(r.get("name") or "").strip()
        if not name:
            continue
        entry, score, status = match_clause(name, r.get("code") or "")
        row = dict(r)
        row["match_status"] = status
        row["match_score"] = round(score, 3)
        if status in ("exact", "strong") and entry:
            row["catalogue_name"] = entry.get("name")
            row["catalogue_code"] = entry.get("code", "")
            row["name"] = entry.get("name")
            matched.append(row)
        else:
            row["suggested_name"] = (entry or {}).get("name", "")
            candidates.append(row)
    return matched, candidates


def demo() -> None:
    """Self-check: the safeguards must hold or the catalogue is worse than none."""
    load_catalogue(force=True)
    # Punctuation, case and the word "clause" itself must not affect matching.
    assert _norm("50:50 Clause") == _norm("  50/50   clause ") == "50 50"
    assert _norm("Terrorism Damage Exclusion") == _norm("exclusion of terrorism damage") \
        or _norm("Terrorism Damage Exclusion") == "terrorism damage"

    if _cache:
        first = _cache[0]
        e, s, st = match_clause(first["name"])
        assert st == "exact" and e is not None, (st, first["name"])
        # An alias must resolve to the same entry.
        for a in first.get("aliases") or []:
            e2, _, st2 = match_clause(a)
            assert st2 == "exact" and e2 is first, (a, st2)

    # Similar wording with NO corroborating code must never auto-match.
    e, s, st = match_clause("Escalation Clauses for the Works")
    assert st in ("candidate", "unmatched"), (st, s)

    # Nonsense stays unmatched.
    e, s, st = match_clause("Zzzz Qqqq Wwww")
    assert st == "unmatched", (st, s)

    m, c = classify_items([{"name": "50:50 Clause"}, {"name": "Totally Unknown Thing"}])
    assert all(x["match_status"] in ("exact", "strong") for x in m)
    assert all(x["match_status"] in ("candidate", "unmatched") for x in c)
    print(f"clause_catalogue OK — {len(_cache or [])} entries, "
          f"{len(m)} matched / {len(c)} candidates in demo")


if __name__ == "__main__":
    demo()
