"""backend/rag/survey_visits.py -- the case's SURVEY VISITS, deterministic (zero AI, no write).

A visit is OUR physical attendance at the loss, read from the COMPLETE active document set
(the same answer whether the documents arrived together or one after another):

  * the case record's date of survey (the survey the instruction records);
  * each of OUR survey records -- a joint inspection report, minutes of a meeting held at
    the site, a record of what was physically verified during our visit (decided by
    content: narrative_guard.our_survey_records) -- through its own survey / meeting date;
  * a past-tense attendance sentence inside such a record ('we visited the site on ...',
    're-inspection was carried out on ...').

Never a visit: an intimation or appointment mail, a telephonic / online / video discussion,
a meeting held at an office, a proposed / scheduled / requested visit, a repairer's or
contractor's own visit, insurer correspondence, a document's own issue date, a date before
the loss. Readings of the same attendance are ONE visit: several records of one day, and
consecutive days (a multi-day survey). A date only an unreliable transcription gives needs
another source on that date.

Each visit carries what its OWN records state -- persons met, where, the item rows, and the
sentences recording damage observed, what was not verified, changes (dismantled / repaired /
replaced / installed), testing and what remained pending -- as EVIDENCE for the narrative
prompt (fire_evidence.render), never as printed text. With one visit (or none) the narrative
is unchanged: no visit is numbered.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
SURVEY_TYPES = ("JIR", "MOM")
# a meeting held away from the site, or not in person, is no visit
_REMOTE_RE = re.compile(r"\b(?:telephon\w*|phone|over\s+(?:the\s+)?call|video|online|virtual|zoom|"
                        r"(?:ms\s+)?teams|google\s*meet|web\s*-?ex|e-?mail)\b", re.I)
_OFFICE_RE = re.compile(r"\b(?:head\s+office|regional\s+office|branch\s+office|corporate\s+office|"
                        r"(?:our|insurer'?s?|surveyor'?s?)\s+office)\b", re.I)
_SITE_RE = re.compile(r"\b(?:site|plant|premises|factory|godown|warehouse|shop|store|unit|works|"
                      r"village|farm|field|location|rooftop|showroom)\b", re.I)
# a past-tense attendance of OURS (never a proposal, a request or a repairer's visit)
_ATTEND_RE = re.compile(
    r"\b(?:we|undersigned|the\s+surveyors?)\s+(?:again\s+|once\s+again\s+|further\s+|subsequently\s+)?"
    r"(?:visited|re-?visited|inspected|re-?inspected|attended)\b|"
    r"\b(?:re-?inspection|site\s+visit|second\s+visit|subsequent\s+visit|further\s+visit|follow-?up\s+visit|"
    r"joint\s+(?:site\s+)?inspection|our\s+visit|our\s+inspection)\s+(?:was|were|has\s+been|had\s+been)\s+"
    r"(?:carried\s+out|conducted|held|made|undertaken|done)\b|"
    r"\b(?:during|at)\s+our\s+(?:\w+\s+)?(?:visit|inspection|survey)\s+(?:on|dated)\b", re.I)
_FUTURE_RE = re.compile(r"\b(?:will|shall|would|propose[sd]?|proposal|plan(?:ned|s)?|schedul\w*|intend\w*|"
                        r"request(?:ed)?\s+to|to\s+be\s+(?:carried|conducted|held|visited)|next\s+visit|"
                        r"awaiting|yet\s+to)\b", re.I)
_REPAIRER_RE = re.compile(r"\b(?:repairer|contractor|vendor|technician|service\s+engineer|oem)\s+"
                          r"(?:visited|attended|inspected)\b", re.I)
_NOTES = (
    ("not_verified", re.compile(r"\bnot\s+(?:been\s+)?(?:physically\s+)?(?:verified|inspected|seen|available)|"
                                r"could\s+not\s+be\s+(?:verified|inspected|seen)|unavailable|already\s+"
                                r"(?:removed|taken\s+away|disposed)|had\s+not\s+been\s+dismantled", re.I)),
    ("changes", re.compile(r"\b(?:dismantled|removed|repaired|replaced|replacement|reinstat\w*|restor\w*|"
                           r"re-?install\w*|installed|cleaned|salvage|kept\s+aside|ordered)\b", re.I)),
    ("testing", re.compile(r"\b(?:test(?:ed|ing|s)?|megger\w*|insulation\s+resistance|el\s+testing|"
                           r"thermograph\w*|examined|commissioning)\b", re.I)),
    ("pending", re.compile(r"\b(?:pending|awaited|yet\s+to|to\s+be\s+(?:submitted|provided|tested|repaired|"
                           r"replaced|verified|assessed)|outstanding)\b", re.I)),
    ("observed", re.compile(r"\b(?:damaged?|burnt|burned|broken|bent|cracked|collapsed|deformed|flooded|"
                            r"submerged|melted|charred|soot\w*|micro-?cracks?|found)\b", re.I)),
)


# The case record stores its date of survey as the API sends it (ISO yyyy-mm-dd, case_api);
# narrative_guard.dates_in reads only dd-mm-yyyy / dd/mm/yyyy / '05 Oct 2026'.
_ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")


def dates_of(value: Any) -> List[Tuple[int, int, int]]:
    """(y, m, d) of every date a value states, ISO included (a list is read as one text)."""
    from backend.rag import narrative_guard as NG
    s = " ".join(str(x) for x in value) if isinstance(value, list) else str(value or "")
    return NG.dates_in(s) + [(int(y), int(m), int(d)) for y, m, d in _ISO_RE.findall(s)]


def _d(t: Tuple[int, int, int]) -> Optional[date]:
    try:
        return date(*t)
    except (TypeError, ValueError):
        return None


def display(dates: Sequence[Tuple[int, int, int]]) -> str:
    """'25-07-2026'; '02-10-2026 and 03-10-2026'; '02-10-2026, 03-10-2026 and 04-10-2026'."""
    s = ["%02d-%02d-%04d" % (d, m, y) for y, m, d in dates]
    return s[0] if len(s) == 1 else ", ".join(s[:-1]) + " and " + s[-1]


def _api(prov: Dict[str, Any], key: str) -> bool:
    return str(((prov or {}).get(key) or {}).get("source") or "") in ("website_api", "api")


def _remote(f: Dict[str, Any]) -> bool:
    """A record of a meeting held by telephone / online or at an office -- never at the site."""
    place = " ".join(str(x) for x in ([f.get("place_held_at")] + list(f.get("survey_locations") or [])
                                      if isinstance(f.get("survey_locations"), list) else [f.get("place_held_at")])
                     if x)
    return bool(place) and bool(_REMOTE_RE.search(place) or _OFFICE_RE.search(place)) and not _SITE_RE.search(place)


def visit_history(repo: Dict[str, Any], fields: Dict[str, Any],
                  prov: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """[{ordinal, label, dates, display, sources, records, attendees, location, items, notes}]
    in date order (see the module docstring). Zero AI; the same documents give the same
    visits in any upload order."""
    from backend.rag import narrative_guard as NG
    from backend.rag.evidence_reconcile import doc_label
    from backend.rag.repo_fill import _schedule_docs, content_key
    repo, fields, prov = repo or {}, fields or {}, prov or {}
    docs = repo.get("documents") or {}
    schedule = _schedule_docs(repo)
    passages = NG.passages_from_bundle(str(repo.get("_cache_bundle") or ""), schedule)
    try:
        unreliable = NG._unreliable_docs(repo, fields, prov)
    except Exception:
        unreliable = set()
    types_map = {n: str((d or {}).get("doc_type") or "") for n, d in docs.items() if n not in schedule}
    ours = set(NG.our_survey_records(types_map, passages, unreliable))
    weak = {n for n, t in types_map.items() if t.upper() in SURVEY_TYPES and n in unreliable}
    records = sorted(ours | weak, key=lambda n: content_key(repo, n))
    loss = next(iter(dates_of(fields.get("date_of_loss"))), None)
    loss_d = _d(loss) if loss else None

    cands: List[Tuple[Tuple[int, int, int], Dict[str, Any]]] = []
    if _api(prov, "date_of_survey"):
        for t in dates_of(fields.get("date_of_survey")):
            cands.append((t, {"label": "case record", "document": None, "strong": True}))
    by_doc_text: Dict[str, List[str]] = {}
    for n, _p, text in passages:
        if n in records:
            by_doc_text.setdefault(n, []).append(str(text or ""))
    for n in records:
        f = (docs.get(n) or {}).get("fields") or {}
        if _remote(f):
            continue
        src = {"label": doc_label(repo, n), "document": n, "strong": n in ours}
        for k in ("date_of_survey", "meeting_date"):
            for t in dates_of(f.get(k)):
                cands.append((t, src))
        for text in by_doc_text.get(n, []):
            for s in NG._sentences(re.sub(r"<[^>]+>", " ", text)):
                if (_ATTEND_RE.search(s) and not _FUTURE_RE.search(s) and not _REMOTE_RE.search(s)
                        and not _REPAIRER_RE.search(s)):
                    for t in dates_of(s):
                        cands.append((t, src))
    by_date: Dict[Tuple[int, int, int], List[Dict[str, Any]]] = {}
    for t, s in cands:
        dt = _d(t)
        if dt and not (loss_d and dt < loss_d):
            by_date.setdefault(t, []).append(s)
    keep = sorted(t for t, ss in by_date.items()
                  if any(s.get("strong") for s in ss) or len({s.get("document") for s in ss}) >= 2)
    visits: List[Dict[str, Any]] = []
    for t in keep:
        if visits and (_d(t) - _d(visits[-1]["dates"][-1])).days <= 1:
            visits[-1]["dates"].append(t)                  # the same (multi-day) attendance
        else:
            visits.append({"dates": [t]})
    try:
        from backend.rag.repo_fill import survey_attendees
        attendees = survey_attendees(repo, fields, prov)
    except Exception:
        attendees = []
    for i, v in enumerate(visits):
        srcs = [s for t in v["dates"] for s in by_date.get(t, [])]
        recs = list(dict.fromkeys(s["document"] for s in srcs if s.get("document")))
        notes: Dict[str, List[str]] = {}
        for n in recs:
            for text in by_doc_text.get(n, []):
                for s in NG._sentences(re.sub(r"<[^>]+>", " ", text)):
                    s = re.sub(r"\s+", " ", s).strip()
                    if len(s) < 12:
                        continue
                    for name, rx in _NOTES:
                        if rx.search(s):
                            bucket = notes.setdefault(name, [])
                            if len(bucket) < 6 and s[:260] not in bucket:
                                bucket.append(s[:260])
                            break
        items = []
        for n in recs:
            for r in ((docs.get(n) or {}).get("fields") or {}).get("item_quantities") or []:
                if isinstance(r, dict) and str(r.get("item") or "").strip() and len(items) < 15:
                    items.append({k: str(r.get(k) or "").strip() for k in
                                  ("item", "quantity", "unit", "condition", "verification_status")})
        place = next((str(((docs.get(n) or {}).get("fields") or {}).get("place_held_at") or "").strip()
                      for n in recs if str(((docs.get(n) or {}).get("fields") or {}).get("place_held_at") or "").strip()),
                     "")
        names = []
        for a in attendees:
            srcs_a = (a.get("source_documents") or [a.get("source_document")]) if isinstance(a, dict) else []
            if any(s in recs for s in srcs_a) and a.get("name") not in names:
                names.append("%s%s" % (a.get("name"), (", " + a["designation"]) if a.get("designation") else ""))
        ordinal = ORDINALS[i] if i < len(ORDINALS) else "%dth" % (i + 1)
        v.update(ordinal=i + 1, label=ordinal, display=display(v["dates"]),
                 dates_text=["%02d-%02d-%04d" % (d, m, y) for y, m, d in v["dates"]],
                 sources=list(dict.fromkeys(s["label"] for s in srcs)), records=recs,
                 attendees=names, location=place, items=items, notes=notes)
        v["dates"] = [list(t) for t in v["dates"]]
    return visits


def visit_dates(visits: Sequence[Dict[str, Any]]) -> List[str]:
    """Every established visit's display date(s), in order."""
    return [str(v.get("display") or "") for v in visits or () if v.get("display")]


def basis(visits: Sequence[Dict[str, Any]]) -> str:
    """What a narrative written from these visits is bound to: their dates, in order."""
    return "|".join(visit_dates(visits))


if __name__ == "__main__":                                   # self-check, offline
    assert display([(2026, 9, 11), (2026, 9, 12)]) == "11-09-2026 and 12-09-2026"
    assert _ISO_RE.findall("2026-10-15") == [("2026", "10", "15")] and not _ISO_RE.findall("Policy no. 2026-27-114")
    assert _d((2026, 13, 40)) is None
    assert _remote({"place_held_at": "Telephonic discussion"}) and not _remote({"place_held_at": "Plant site, Qzpur"})
    assert _remote({"place_held_at": "Insurer's office, Mumbai"})
    assert _ATTEND_RE.search("We visited the site again on 06-08-2026.")
    assert _FUTURE_RE.search("We propose to visit the site again on 28-08-2026.")
    print("survey_visits self-check OK")
