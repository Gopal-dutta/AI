"""Offline, read-only writing checks. Evidence authority remains with ng3.

These are conservative review signals, not a grammar certifier or a fact extractor.
Nothing here rewrites a sentence, approves evidence, or calls a provider.
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping, Sequence

WRITING_CONTRACT = """AKG HUMAN SURVEYOR WRITING CONTRACT
Write as an experienced insurance surveyor for claims teams, underwriters,
engineers, loss adjusters and insured representatives. Use plain professional
English, not casual, academic or legalistic padding. Formal does not mean complicated.
Use the simplest ordinary surveyor wording that preserves the exact meaning.
In ordinary prose, where semantically correct, prefer 'flood water entered the
premises' to 'inundated the premises', and 'water entered' to 'water ingress
occurred'. Split 'resulting in water ingress' into the actual event: 'Flood water
entered ...'. Instead of 'corroborated the stated level', state the physical
observation directly: 'Water marks of a similar height were observed.'
Instead of 'aforementioned', name the item or say 'the affected item'. Instead
of 'the same was observed', state directly what was observed. Prefer 'grocery
items' to 'grocery merchandise' only where the meaning is preserved.
Do not replace a complicated word with another complicated synonym. These are
contextual preferences, NOT global bans on inundation, ingress or comprising.
Retain precise technical/OEM expressions such as 'water ingress through the
cable gland', quoted statements and policy wording. Never change exhaustive
list semantics: 'including' is only for non-exhaustive lists. For an exhaustive
list, use a direct list or 'consisting of' where needed. Factual semantics
always override style simplification. Examples never supply case evidence.
Ordinarily use one material idea per sentence. Use full stops, not ordinary
semicolon chaining. Preserve unavoidable technical expressions and source quotations.
Avoid AI/legalistic filler: supported that account, corroborated the aforesaid,
it is pertinent to mention, it may be noted that, it is worthwhile to mention,
in view of the foregoing, with regard to the aforesaid, aforementioned,
thereby establishing, the same was observed, further revealed,
it was further observed that, it is evident from the above,
accordingly it can be construed, the subject matter under consideration.
Do not replace filler with another formal synonym. Avoid casual 'basically',
'pretty much', 'stuff' or 'things' where a precise supported noun exists.
Keep genuine technical terms: IGBT, flashover, SCADA, winding-to-ground fault,
main bearing, generator, inverter, transformer, relay, insulation resistance,
OEM, repairable, reconditionable, total loss, salvage, underinsurance, excess,
deductible, Business Interruption, prima facie, Inland Transit and SRCC.
Keep the surrounding sentence simple. Do not guess or spell-correct identifiers.
Preserve every material supported date, time, location, quantity, unit, identity,
make/model/serial/rating/capacity, condition, test, cause, repair/OEM finding,
document/police/salvage/claim/survey status and section-owned policy fact.
Preserve uncertainty, negation and conflicting source values; never pick a winner.
FACT OWNERSHIP: Occurrence owns what happened and when; Cause owns why/how;
Nature & Extent owns affected property and condition; Observations owns what
we inspected, checked or verified. Affected Items owns item specifications and
quantities; Policy Particulars owns policy/period/SI/excess; Insured's Claim owns
claim amount/status/category, not inventory. Brief references are allowed only
to explain a new finding. Do not retell a complete fact across sections.
ATTRIBUTION: distinguish our observations, joint-inspection records and verified
driver/insured accounts. Natural 'As informed by the driver/Insured' is allowed
only for admissible verified testimony. Never turn reported into observed, or
approximately into exactly. Pending/unverified statements provide ZERO evidence.
Existing ng3 provenance and statement-fidelity rules remain authoritative.
Natural 'We observed', 'We verified' and 'During our survey' are allowed.
Do not force variety or add 'Further' merely to change an opening. Avoid only
mechanically excessive identical openings; prefer accuracy to artificial variation.
NO FORCED LENGTH: material facts determine length, not words, sentences, bullets,
paragraph quotas or page filling. Use only as many points/paragraphs as distinct
material facts require. FSR adds detail only when additional verified evidence
and final assessment exist. NEVER pad and NEVER drop a material fact for brevity.
Use bullets where the report format expects points and they help: one distinct
finding per complete point, no point to meet a minimum count. Otherwise use prose.
Client prose dates use DD-MM-YYYY. Do not alter policy/claim/model/serial
identifiers or confirmed quoted statement text. Write English; keep legal names
and identifiers as sourced. Never guess a translation or print OCR garbage.
No fragments, double words ('the the', 'due to due to'), duplicate punctuation,
unclosed brackets, leaked headings, raw markdown/JSON or known spelling/tense errors.
Every sentence must add a fact, finding, measurement, cause, condition,
verification, status or grounded conclusion. Data-rich, not word-rich.
Prefer 'The flood water entered the shop and storage rooms.' to ornate ingress prose.
Prefer 'The electrical panel was found damaged during inspection.' to 'Physical
inspection further revealed that the aforementioned electrical panel...'.
Prefer 'The IGBT module was found damaged due to flashover.' when supported.
For independently recorded flood evidence: 'During the joint inspection, water
marks up to approximately 2 feet were observed on the walls of the shop and
storage rooms.' If two different facts matter, state flood entry separately
from observed water marks; do not merge testimony into our own observations.
Output only the requested section text, without a heading, metadata or commentary.
If the prompt requires a JSON container, return that schema only: these writing
rules apply to its prose values, not the structural keys or non-prose records.
"""

QUALITY_KEY = "_narrative_quality"
_SAFETY_OMISSIONS = {"UNVERIFIED_STATEMENT_EXCLUDED", "UNSUPPORTED_CLAIM",
                     "SUPPORT_INSUFFICIENT", "CONFLICT_UNRESOLVED",
                     "OCR_REQUIRES_CONFIRMATION"}
PROSE_KEYS = (
    "incident_in_brief", "cause_of_loss", "nature_extent_of_damage",
    "our_observations", "observation_and_findings", "ila_occurrence",
    "fire_circumstances", "fire_nature_extent", "fire_observations",
    "fire_pp_cause", "preamble", "about_the_insured", "item_description",
    "page1_survey_brief", "project_description",
)
_OWNER = {"fire_observations": "observations", "our_observations": "observations",
          "observation_and_findings": "observations", "ila_occurrence": "combined",
          "fire_pp_cause": "cause", "cause_of_loss": "cause"}
_FILLER = re.compile(
    r"\b(?:supported that account|corroborated the aforesaid|it is pertinent to mention|"
    r"it may be noted that|it is worthwhile to mention|in view of the foregoing|"
    r"with regard to the aforesaid|aforementioned|thereby establishing|"
    r"the same was observed|further revealed|it was further observed that|"
    r"it is evident from the above|accordingly,? it can be construed|"
    r"the subject matter under consideration|flashover-related impairment|"
    r"basically|pretty much|stuff)\b", re.I)
_VERB = re.compile(r"\b(?:is|are|was|were|has|have|had|be|been|being|"
                   r"entered|overturned|reported|recorded|observed|found|verified|"
                   r"inspected|checked|occurred|failed|caused|remains?|"
                   r"confirmed|shows?|showed|requires?|received|stated)\b", re.I)
_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\s*(?:feet|ft|metres?|meters?|m|cm|mm)\b", re.I)

_TECHNICAL_CONTEXT = re.compile(
    r"\b(?:OEM|cable gland|ingress protection|IP\d{2}|gasket|winding|"
    r"transformer|inverter|enclosure|technical specification)\b", re.I)
_ORDINARY_WATER_WORDING = re.compile(
    r"\binundated\s+(?:the\s+)?(?:premises|shop|storerooms?)\b|"
    r"\b(?:premises|shop|storerooms?)\s+(?:was|were)\s+inundated\b|"
    r"\bresulting\s+in\s+water\s+ingress\b|"
    r"\bwater\s+ingress\s+up\s+to\s+(?:approximately\s+|about\s+)?"
    r"\d+(?:\.\d+)?\s*(?:feet|ft|metres?|meters?|m|cm|mm)\b|"
    r"\bcorroborated\s+the\s+(?:stated\s+level|insured['’]s\s+account)\b", re.I)


def _complex_wording(sentence: str) -> bool:
    """Narrow ordinary-prose signals, never a replacement/spelling dictionary.

    Attributed OEM/technical context is deliberately left alone. A single
    exhaustive 'comprising' list is not a defect. Only clear ordinary stock
    lists with repetition or a non-exhaustive tail get a review signal.
    """
    if _TECHNICAL_CONTEXT.search(sentence):
        return False
    if _ORDINARY_WATER_WORDING.search(sentence):
        return True
    return bool(re.search(r"\b(?:stock|grocery)\b", sentence, re.I)
                and "," in sentence and re.search(r"\bcomprising\b", sentence, re.I)
                and (len(re.findall(r"\bcomprising\b", sentence, re.I)) > 1
                     or re.search(r"\band\s+other\s+(?:grocery\s+)?(?:items|merchandise)\b",
                                  sentence, re.I)))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).casefold()).strip()


def _sentences(text: str) -> list[str]:
    # Full stops inside decimal numbers, abbreviations and identifiers stay intact.
    text = re.sub(r"\b(?:Rs|M/s|Ltd|No|Dr|Mr|Ms)\.",
                  lambda m: m.group().replace(".", "\x00"), text)
    return [s.replace("\x00", ".").strip() for s in
            re.split(r"(?<=[.!?])\s+(?=[A-Z\"'])|\n+", text) if s.strip()]


def fact_signature(sentence: str) -> tuple | None:
    """Narrow water-mark signature. Never delete or equate other shared-word facts.

    Location/negation/uncertainty/attribution are part of the signature; dates or
    identifiers require separate review and deliberately disable this heuristic.
    """
    s = _norm(sentence)
    if not (re.search(r"water\s*marks?|signs of water", s) and "wall" in s):
        return None
    if re.search(r"\d{2}[-/]\d{2}[-/]\d{4}|\b[A-Z]+-\d+", sentence):
        return None
    measurements = []
    for m in _NUMBER.finditer(s):
        value, unit = re.match(r"(\d+(?:\.\d+)?)\s*(.*)", m.group()).groups()
        unit = {"ft": "feet", "meter": "m", "meters": "m",
                "metre": "m", "metres": "m"}.get(unit, unit)
        measurements.append((value, unit))
    if not measurements:
        return None
    location = tuple(sorted(set(re.findall(
        r"\b(?:shop|storerooms?|storage|rear|front|north|south|east|west|first|ground)\b", s))))
    semantics = tuple(sorted(set(re.findall(
        r"\b(?:no|not|approximately|about|reported|reportedly|suspected|possible)\b", s))))
    return ("water_mark", "walls", tuple(measurements), location, semantics)


def validate(fields: Mapping[str, Any], keys: Sequence[str] = PROSE_KEYS) -> dict:
    """Return internal review findings. Quotes/transcriptions are never inspected."""
    findings = []
    prior = []

    def flag(section, code, sentence, severity="review", related=None):
        f = dict(section=section, code=code, severity=severity, text=sentence)
        if related:
            f["related_section"] = related
        findings.append(f)

    for key in dict.fromkeys(keys):
        if key not in PROSE_KEYS:  # protects statement quotes even with explicit keys
            continue
        text = fields.get(key)
        if not isinstance(text, str) or not text.strip():
            continue
        # Check JSON before masking quoted strings (JSON keys are double-quoted).
        try:
            parsed = json.loads(text) if text.lstrip().startswith(("[", "{")) else None
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)) or re.search(r'^\s*[\[{]\s*[\{"\']|"\w+"\s*:', text):
            flag(key, "RAW_JSON", text)
        # Quoted source expressions are not ordinary prose. Outer Quote/Unquote
        # blocks and double-quoted literals keep source grammar, punctuation/dates.
        text = re.sub(r"\bQuote\b.*?\bUnquote\b", "", text, flags=re.S | re.I)
        text = re.sub(r'"[^"\n]*"|“[^”\n]*”', "", text)
        if re.search(r"(?m)^\s*#{1,6}\s|```|\*\*", text):
            flag(key, "MARKDOWN_LEAK", text)
        if re.search(r"(?:@\s*[SOQ]\s+RS|\b[QO]\s+(?:\d+\s+)?RS\b|\b025\s+RS\b)", text, re.I):
            flag(key, "OCR_NOISE", text)
        if any(text.count(a) != text.count(b) for a, b in (("(", ")"), ("[", "]"))):
            flag(key, "UNBALANCED_BRACKETS", text)
        openings = []
        for sentence in _sentences(text):
            body = re.sub(r"^\s*(?:[•➤*-]|\d+[.)])\s*", "", sentence)
            if len(body.split()) > 45:
                flag(key, "LONG_SENTENCE", body, "advisory")
            if ";" in body:
                flag(key, "SEMICOLON_CHAIN", body)
            if _FILLER.search(body):
                flag(key, "FILLER", body)
            if _complex_wording(body):
                flag(key, "COMPLEX_WORDING", body)
            if re.search(r"\b(the|a|an|and|was|were|is|to|of)\s+\1\b|\bdue to\s+due to\b", body, re.I):
                flag(key, "REPEATED_WORD", body)
            if re.search(r"[!?;,]{2,}|\.{2}(?!\.)", body):
                flag(key, "DUPLICATE_PUNCTUATION", body)
            if re.fullmatch(r"(?:It is important to record this|The above speaks for itself|"
                            r"Several things were observed|This matter requires due consideration)[.!]?", body, re.I):
                flag(key, "NO_INFORMATION", body)
            if re.match(r"^(?:and|because|which|due to)\b", body, re.I) and not _VERB.search(body):
                flag(key, "FRAGMENT", body)
            elif len(body.split()) <= 4 and not _VERB.search(body) and body.endswith("."):
                flag(key, "POSSIBLE_FRAGMENT", body, "advisory")
            if re.search(r"\b(?:was were|were was|we was|it were|they was)\b", body, re.I):
                flag(key, "GRAMMAR", body)
            if re.search(r"\b(?:recieved|occured|seperately|damged)\b", body, re.I):
                flag(key, "OBVIOUS_SPELLING", body)
            opening = tuple(re.findall(r"\b\w+\b", body.casefold())[:3])
            openings.append(opening)
            if len(openings) >= 5 and len(set(openings[-5:])) == 1:
                flag(key, "MECHANICAL_OPENINGS", body, "advisory")
            normalized = _norm(body)
            signature = fact_signature(body)
            for previous_key, previous_text, previous_sig in prior:
                # Aliases refer to the same section, not independent repetitions.
                if previous_key != key and _OWNER.get(previous_key, previous_key) == _OWNER.get(key, key):
                    continue
                if previous_text == normalized and len(body.split()) >= 6:
                    flag(key, "EXACT_REPEAT", body, related=previous_key)
                    break
                if signature and signature == previous_sig:
                    flag(key, "POSSIBLE_FACT_REPEAT", body, "advisory", previous_key)
                    break
            prior.append((key, normalized, signature))
    return {"version": "nq1", "status": "REQUIRES_SURVEYOR_REVIEW" if findings else "PASS",
            "requires_surveyor_review": bool(findings), "findings": findings}


def apply(fields: dict, keys: Sequence[str] = PROSE_KEYS) -> dict:
    result = validate(fields, keys)
    fields[QUALITY_KEY] = json.dumps(result, ensure_ascii=False)
    return result


def fact_coverage(inventory: Sequence[Mapping[str, Any]], fields: Mapping[str, Any]) -> dict:
    """Fixture inventory oracle: owner/table text or explicit safety disposition.

    Inventory precedes prose. All required tokens must occur in ONE allowed home;
    tokens split across unrelated sections do not satisfy a material proposition.
    This tests retention, not evidentiary admissibility (ng3 still owns that).
    """
    represented, omitted, unaccounted = [], [], []
    for fact in inventory:
        if fact.get("safety_reason") in _SAFETY_OMISSIONS:
            omitted.append({"id": fact["id"], "reason": fact["safety_reason"]})
        elif fact.get("safety_reason"):
            unaccounted.append(fact["id"])  # brevity/style is never a safety omission
        elif any(all(re.search(r"(?<!\w)" + re.escape(_norm(t)) + r"(?!\w)",
                              _norm(str(fields.get(k, "")))) for t in fact["tokens"])
                 for k in fact["homes"]):
            represented.append(fact["id"])
        else:
            unaccounted.append(fact["id"])
    return {"MATERIAL_FACTS_TOTAL": len(inventory), "MATERIAL_FACTS_REPRESENTED": len(represented),
            "MATERIAL_FACTS_SAFETY_OMITTED": len(omitted),
            "MATERIAL_FACTS_UNACCOUNTED": len(unaccounted), "unaccounted": unaccounted,
            "safety_omissions": omitted}
