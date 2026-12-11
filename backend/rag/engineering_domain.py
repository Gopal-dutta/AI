"""
engineering_domain.py — AKG ClaimBrain — ENGINEERING INSURANCE DOMAIN KNOWLEDGE
==============================================================================
Reference knowledge ONLY. Never case evidence.

AUTHORITY ORDER (enforced by every function here, never bypassed):
    1. actual case documents / actual policy evidence
    2. explicit human-confirmed case data
    3. existing AKG ClaimBrain business rules
    4. this module  (approved engineering-domain reference knowledge)
    5. general model knowledge

What this module IS for
    - answering "WHAT SHOULD I LOOK FOR?" (retrieval vocabulary, field
      discovery hints, extraction prompt vocabulary)
    - answering "HOW SHOULD I UNDERSTAND THIS TERM?" (ontology + aliases)
    - raising FLAGS a surveyor should verify against the actual wording

What this module is NEVER for
    - answering "WHAT IS TRUE FOR THIS CASE?"
    - writing, defaulting or inferring any report field value
    - asserting that a cover / warranty / exclusion / excess exists
    - overriding a policy wording, an endorsement or a human-confirmed value

Every public function is deterministic, local and free. No LLM call, no
network, no I/O beyond reading `backend/data/engineering_profiles.json` once.

The data file is the extension point: a new engineering class (CPM, Machinery
Breakdown, Boiler, Electronic Equipment, ...) is a new JSON object, not new
code. Solar / WTG / Erection remain the authoritative implemented formats and
their report schemas are untouched by anything here.

Source of the terminology: Engineering Insurance IC 77 (Sashi Publications),
pp. 127-152. Rates, premiums, discounts and tariff percentages are
deliberately NOT imported — the business is de-tariffed and the source itself
says premium is decided case to case.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

_DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "data", "engineering_profiles.json")

_CACHE: Optional[Dict[str, Any]] = None

# The disclaimer that must travel with every piece of domain vocabulary that
# reaches a prompt. Without it a vocabulary list reads as an assertion.
DOMAIN_DISCLAIMER = (
    "These are terms this CLASS of engineering policy commonly uses. They are "
    "vocabulary to help you RECOGNISE what the document in front of you says. "
    "They are NOT facts about this case: never report a cover, warranty, "
    "exclusion, excess, period or amount because it appears in this list. If "
    "the document does not state it, it does not exist."
)


def _load() -> Dict[str, Any]:
    global _CACHE
    if _CACHE is None:
        try:
            with open(_DATA, "r", encoding="utf-8") as f:
                _CACHE = json.load(f)
        except Exception as e:                       # pragma: no cover
            log.warning("engineering_profiles.json unavailable (%s) — domain "
                        "knowledge disabled", e)
            _CACHE = {"ontology": {}, "profiles": {}}
    return _CACHE


def ontology() -> Dict[str, Any]:
    return _load().get("ontology", {}) or {}


def profiles() -> Dict[str, Any]:
    return _load().get("profiles", {}) or {}


def get_profile(profile_id: str) -> Dict[str, Any]:
    return dict(profiles().get(profile_id or "", {}) or {})


def list_profiles() -> List[str]:
    return list(profiles().keys())


# ─────────────────────────────────────────────────────────────────────────────
# Profile detection
#
# An explicitly chosen sub_type ALWAYS wins — the surveyor picked it and
# `report_schema` is keyed on it. Detection only ever names the finer
# engineering CLASS (CPM vs MB vs Boiler ...) for vocabulary and flag purposes.
# ─────────────────────────────────────────────────────────────────────────────
_SUB_TYPE_DEFAULT = {"solar": "SOLAR", "wtg": "WTG", "erection": "ERECTION"}


def detect_profile(text: str = "", policy_type: str = "",
                   sub_type: str = "") -> str:
    """Best-effort engineering class for THIS case. Returns a profile id.

    `sub_type` (the surveyor's own choice) pins the report format; it is used
    as the floor, and detection may only refine it to a class that maps back to
    the same sub_type. Nothing here changes a report schema.
    """
    floor = _SUB_TYPE_DEFAULT.get((sub_type or "").strip().lower(), "")
    hay = f"{policy_type}\n{text or ''}"
    if len(hay) > 200_000:
        hay = hay[:200_000]

    best, best_score = "", 0
    for pid, prof in profiles().items():
        pats = prof.get("detect") or []
        score = 0
        for p in pats:
            try:
                score += len(re.findall(p, hay, re.I))
            except re.error:
                continue
        # The policy TYPE line is worth more than a passing mention in prose.
        if policy_type:
            for cls in prof.get("policy_classes") or []:
                if cls.lower() in policy_type.lower():
                    score += 5
        if score > best_score:
            best, best_score = pid, score

    if not best_score:
        return floor or "GENERAL_ENGINEERING"
    if floor and get_profile(best).get("sub_type") != get_profile(floor).get("sub_type"):
        # Detection disagrees with the surveyor's chosen format. The surveyor
        # wins on format; the detected class is still useful vocabulary, so
        # keep the floor and let `related_profiles` surface the other one.
        return floor
    return best


def related_profiles(text: str = "", policy_type: str = "",
                     sub_type: str = "", limit: int = 3) -> List[str]:
    """Every engineering class this case shows signals for, strongest first.
    Used for retrieval vocabulary — a Solar case whose loss is an inverter
    breakdown legitimately wants Machinery Breakdown vocabulary too."""
    hay = f"{policy_type}\n{text or ''}"[:200_000]
    scored: List[Tuple[int, str]] = []
    for pid, prof in profiles().items():
        s = 0
        for p in prof.get("detect") or []:
            try:
                s += len(re.findall(p, hay, re.I))
            except re.error:
                continue
        for cls in prof.get("policy_classes") or []:
            if policy_type and cls.lower() in policy_type.lower():
                s += 5
        if s:
            scored.append((s, pid))
    scored.sort(reverse=True)
    out = [pid for _, pid in scored[:limit]]
    floor = _SUB_TYPE_DEFAULT.get((sub_type or "").strip().lower(), "")
    if floor and floor not in out:
        out.insert(0, floor)
    return out[:limit] or ([floor] if floor else [])


# ─────────────────────────────────────────────────────────────────────────────
# Retrieval / field-discovery support
# ─────────────────────────────────────────────────────────────────────────────
def _alias_index() -> Dict[str, List[str]]:
    idx: Dict[str, List[str]] = {}
    for cid, c in ontology().items():
        terms = [c.get("label", cid)] + list(c.get("aliases") or [])
        low = [t.lower() for t in terms if t]
        for t in low:
            idx.setdefault(t, [])
            for other in low:
                if other != t and other not in idx[t]:
                    idx[t].append(other)
    return idx


_ALIAS_IDX: Optional[Dict[str, List[str]]] = None


def expand_query_terms(query: str, limit: int = 8) -> List[str]:
    """Domain synonyms for a user question — retrieval vocabulary only.

    "what is the deductible" also searches "excess", "deductible franchise",
    "policy excess", "time excess". It never changes an answer; it only widens
    what the retriever is allowed to find, and every returned chunk is still
    real document text.
    """
    global _ALIAS_IDX
    if _ALIAS_IDX is None:
        _ALIAS_IDX = _alias_index()
    q = (query or "").lower()
    out: List[str] = []
    for term, syns in _ALIAS_IDX.items():
        if len(term) < 4 or term not in q:
            continue
        for s in syns:
            if s not in q and s not in out:
                out.append(s)
        if len(out) >= limit:
            break
    return out[:limit]


def concept_terms(profile_id: str) -> List[str]:
    """Every alias of every concept this engineering class cares about."""
    prof = get_profile(profile_id)
    onto = ontology()
    out: List[str] = []
    for cid in prof.get("concepts") or []:
        c = onto.get(cid) or {}
        for t in [c.get("label", "")] + list(c.get("aliases") or []):
            if t and t not in out:
                out.append(t)
    for v in prof.get("vocabulary") or []:
        if v not in out:
            out.append(v)
    return out


def extraction_hints(profile_id: str, max_chars: int = 1800) -> str:
    """A vocabulary block for a policy-extraction prompt.

    Deliberately NOT a field list and NOT a checklist of things to report: it
    names terms so the model recognises them if they are printed, and it says
    in as many words that nothing here may be assumed.
    """
    prof = get_profile(profile_id)
    if not prof:
        return ""
    onto = ontology()
    lines: List[str] = []
    for cid in prof.get("concepts") or []:
        c = onto.get(cid) or {}
        label = c.get("label") or cid
        al = [a for a in (c.get("aliases") or []) if a.lower() != label.lower()]
        line = f"- {label}"
        if al:
            line += " (also printed as: " + ", ".join(al[:6]) + ")"
        lines.append(line)
    vocab = prof.get("vocabulary") or []
    body = (
        f"===== ENGINEERING DOMAIN VOCABULARY — {prof.get('label', profile_id)} "
        f"(reference only) =====\n"
        f"{DOMAIN_DISCLAIMER}\n\n"
        "Concepts a policy of this class may print, and the wordings they hide "
        "behind:\n" + "\n".join(lines)
    )
    if vocab:
        body += ("\n\nEquipment / party terms common to this class: "
                 + ", ".join(vocab[:24]))
    return body[:max_chars]


# ─────────────────────────────────────────────────────────────────────────────
# Domain consistency checks — FLAG, never repair, never populate.
#
# Every note is a question for the surveyor, written so it can only be read as
# "verify this against the wording", never as a finding. They join
# `fields["_policy_discrepancies"]`, which is shown in the Report Builder's
# reconciliation panel and is NEVER printed in the client's report.
# ─────────────────────────────────────────────────────────────────────────────
_PREFIX = "DOMAIN_CHECK"

_DMY = [
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), (1, 2, 3)),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})\b"), (3, 2, 1)),
]


def _as_date(s: Any) -> Optional[date]:
    t = str(s or "").strip()
    if not t:
        return None
    for rx, (yi, mi, di) in _DMY:
        m = rx.search(t)
        if not m:
            continue
        try:
            y = int(m.group(yi))
            if y < 100:
                y += 2000
            return date(y, int(m.group(mi)), int(m.group(di)))
        except (ValueError, IndexError):
            continue
    return None


def _period_dates(period: str) -> Tuple[Optional[date], Optional[date]]:
    found: List[date] = []
    for rx, (yi, mi, di) in _DMY:
        for m in rx.finditer(str(period or "")):
            try:
                y = int(m.group(yi))
                if y < 100:
                    y += 2000
                found.append(date(y, int(m.group(mi)), int(m.group(di))))
            except (ValueError, IndexError):
                continue
    if not found:
        return None, None
    found.sort()
    return found[0], found[-1]


_EXCH_PARTS = re.compile(
    r"\b(belt|belts|rope|ropes|chain|chains|blade|blades|cutter|cutters|"
    r"die|dies|mould|moulds|mold|molds|knive|knives|tyre|tyres|tire|tires|"
    r"conveyor\s+belt|exchangeable\s+(?:part|tool))\b", re.I)

_FIRE_CAUSE = re.compile(r"\b(fire|burn|burnt|blaze|conflagration)\b", re.I)
_TRANSIT_CAUSE = re.compile(
    r"\b(in\s+transit|during\s+transit|while\s+being\s+transported|"
    r"on\s+the\s+way\s+to|shifting\s+from\s+one\s+(?:project\s+)?site)\b", re.I)


def domain_notes(profile_id: str, fields: Dict[str, Any],
                 policy_structure: Optional[Dict[str, Any]] = None) -> List[str]:
    """Reference-guided consistency questions for this case.

    Returns a list of `DOMAIN_CHECK: ...` strings. It reads only values the
    pipeline already extracted from the documents; it never invents one, never
    writes one back, and every note says out loud that the policy wording
    decides.
    """
    prof = get_profile(profile_id)
    if not prof:
        return []
    checks = set(prof.get("checks") or [])
    if not checks:
        return []
    f = fields or {}
    notes: List[str] = []

    def _g(*keys: str) -> str:
        for k in keys:
            v = f.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""

    dol = _as_date(_g("date_of_loss"))
    comm = _as_date(_g("erection_commissioning_date", "commissioning_date",
                       "solar_commissioning_date", "wtg_commissioning_date"))
    p_from, p_to = _period_dates(_g("policy_period"))
    cause = _g("cause_of_loss", "cause_of_loss_short", "incident_in_brief")
    items = _g("affected_items_specification", "item_description",
               "affected_item_name")

    # IC 77 p.131 — an erection period of insurance ends on commissioning
    # (completion of testing) or handing over to the principal, whichever is
    # earlier. `report._ear_claim_note` already renders the deterministic
    # conclusion for the report; this only asks the surveyor to confirm the
    # dates behind it, and only when the two disagree with each other.
    if "ear_commissioning" in checks and dol and comm and comm < dol:
        notes.append(
            f"{_PREFIX} EAR_PERIOD: commissioning is recorded as {comm.isoformat()} "
            f"and the loss as {dol.isoformat()}. Erection cover normally ceases at "
            f"commissioning or handover, whichever is earlier — confirm which "
            f"section of the policy was in force on the date of loss.")

    # IC 77 p.131 note 9 — the testing period may not exceed 12 months.
    if "testing_period_length" in checks and p_from and p_to and comm:
        if comm > p_to:
            notes.append(
                f"{_PREFIX} TESTING_PERIOD: commissioning ({comm.isoformat()}) is "
                f"after the policy expiry ({p_to.isoformat()}). Confirm whether an "
                f"extension or a testing-period endorsement was issued.")

    # IC 77 CPM exclusion (i) — loss in transit from or to a project site is
    # outside the CPM scope and belongs to a marine cover.
    if ("cpm_transit_scope" in checks or "erection_transit_scope" in checks) \
            and cause and _TRANSIT_CAUSE.search(cause):
        notes.append(
            f"{_PREFIX} TRANSIT_SCOPE: the recorded cause mentions transit. "
            f"Confirm whether the damage occurred within the insured site or in "
            f"transit, and which policy section (or a separate marine cover) "
            f"responds.")

    # IC 77 CPM exclusion (d)/(e) and MB "risk not covered" (1) — exchangeable
    # parts and tools are commonly excluded.
    if ("cpm_exchangeable_parts" in checks or "mb_exchangeable_parts" in checks) \
            and items and _EXCH_PARTS.search(items):
        notes.append(
            f"{_PREFIX} EXCHANGEABLE_PARTS: the affected items include parts that "
            f"engineering wordings commonly treat as exchangeable/wearing parts "
            f"(belts, ropes, chains, blades, cutters, dies, moulds, tyres). "
            f"Check the policy's own exclusion list before admitting them.")

    # IC 77 CPM exclusion (c) — electrical/mechanical breakdown is excluded
    # under CPM (it is the subject of a Machinery Breakdown policy instead).
    if "cpm_breakdown_exclusion" in checks and cause and \
            re.search(r"\b(breakdown|internal\s+explosion|mechanical\s+failure|"
                      r"electrical\s+failure)\b", cause, re.I):
        notes.append(
            f"{_PREFIX} CPM_BREAKDOWN: the recorded cause reads as an "
            f"electrical/mechanical breakdown, which CPM wordings commonly "
            f"exclude. Confirm the operative section and whether a Machinery "
            f"Breakdown cover exists.")

    # IC 77 Boiler Explosion general exclusion (1) — fire and allied perils.
    if "boiler_fire_exclusion" in checks and cause and _FIRE_CAUSE.search(cause):
        notes.append(
            f"{_PREFIX} BOILER_FIRE: the recorded cause mentions fire. Boiler "
            f"explosion wordings commonly exclude fire and allied perils. "
            f"Confirm which policy responds.")

    # IC 77 Boiler warranties 1-3 — statutory/competent-person inspection and a
    # certificated attendant are standing warranties on this class.
    if "boiler_statutory_inspection" in checks:
        notes.append(
            f"{_PREFIX} BOILER_WARRANTY: boiler and pressure-plant wordings "
            f"normally warrant periodic statutory inspection and operation by a "
            f"certificated attendant. Verify the inspection certificate and the "
            f"attendant's competency certificate against the policy warranties.")

    # IC 77 MB general instruction 5 — machines under erection/testing are
    # insured under MB only after successful commissioning.
    # a commissioning dated AFTER the loss is the machine's return to service after the repair,
    # never its original commissioning (the machine was running when it broke down)
    _dol = _as_date(_g("date_of_loss"))
    if ("mb_commissioned_before_cover" in checks and comm and p_from and comm > p_from
            and not (_dol and comm > _dol)):
        notes.append(
            f"{_PREFIX} MB_COMMISSIONING: the machine's commissioning "
            f"({comm.isoformat()}) is after the policy inception "
            f"({p_from.isoformat()}). Machinery Breakdown cover normally attaches "
            f"only after successful commissioning — confirm the attachment date.")

    # IC 77 EEI — Section II (data media) and Section III (increased cost of
    # working) are payable only if Section I responds.
    if "eei_section_dependency" in checks:
        ps = policy_structure or {}
        names = " ".join(str(r.get("name") or "") for r in (ps.get("addon_covers") or []))
        if re.search(r"data\s*media|increased\s*cost\s*of\s*working", names, re.I):
            notes.append(
                f"{_PREFIX} EEI_SECTION_LINK: an external-data-media or "
                f"increased-cost-of-working cover is present. These normally pay "
                f"only when the Section I material-damage claim is admissible — "
                f"confirm the dependency in the wording.")

    return notes


# ─────────────────────────────────────────────────────────────────────────────
# Self-check — `venv\Scripts\python.exe backend\rag\engineering_domain.py`
# ─────────────────────────────────────────────────────────────────────────────
def _selfcheck() -> None:
    assert profiles(), "no profiles loaded"
    assert ontology(), "no ontology loaded"
    for pid in ("SOLAR", "WTG", "ERECTION", "CAR", "CPM",
                "MACHINERY_BREAKDOWN", "BOILER", "ELECTRONIC_EQUIPMENT"):
        assert pid in profiles(), pid

    # Detection never overrides an explicit sub_type's report format.
    assert detect_profile("wind turbine nacelle", sub_type="Solar") == "SOLAR"
    assert detect_profile("erection all risks contract works",
                          sub_type="Erection") in ("ERECTION", "CAR", "CPM")
    assert detect_profile("", sub_type="") == "GENERAL_ENGINEERING"
    assert detect_profile("machinery breakdown policy",
                          policy_type="MACHINERY BREAKDOWN") == "MACHINERY_BREAKDOWN"

    # Vocabulary carries the disclaimer and asserts nothing.
    h = extraction_hints("ERECTION")
    assert "never report a cover" in h.lower()
    assert "reference only" in h.lower()
    assert extraction_hints("NOPE") == ""

    # Query expansion returns synonyms, not answers.
    ex = expand_query_terms("what is the deductible on this policy")
    assert any("excess" in t for t in ex), ex

    # Flags fire only from extracted values, and read as questions.
    n = domain_notes("ERECTION", {"date_of_loss": "12-05-2026",
                                  "erection_commissioning_date": "01-01-2026"})
    assert any("EAR_PERIOD" in x for x in n), n
    assert all(x.startswith("DOMAIN_CHECK") for x in n)
    # Nothing at all when the case says nothing.
    assert domain_notes("ERECTION", {}) == []
    assert domain_notes("GENERAL_ENGINEERING", {"date_of_loss": "12-05-2026"}) == []

    n2 = domain_notes("MACHINERY_BREAKDOWN",
                      {"item_description": "conveyor belts and cutter blades"})
    assert any("EXCHANGEABLE_PARTS" in x for x in n2), n2

    print("engineering_domain self-check OK — %d profiles, %d concepts"
          % (len(profiles()), len(ontology())))


if __name__ == "__main__":       # pragma: no cover
    _selfcheck()
