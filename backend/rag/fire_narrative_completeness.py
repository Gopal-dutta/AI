"""Read-only Fire ILA completeness checks, using the existing evidence package.

These signals request review; they never supply facts, rewrite a manual edit,
infer damage, call a provider or impose a minimum length. ng3 remains the
authority on factual support. Exact lexical coverage is deliberately a review
signal, not a claim that a paraphrase is false.
"""
from __future__ import annotations

import json
import re


def unusable(text):
    value = str(text or "").strip()
    if re.match(r'^\s*\{\s*"[^"]+"\s*:', value):
        return True
    if value.startswith(("{", "[")):
        try:
            if isinstance(json.loads(value), (dict, list)):
                return True
        except ValueError:
            pass
    return (not value or value.casefold().rstrip(".") in {
        "none", "null", "n/a", "na", "not available", "to be filled by user",
        "nature & extent of damage", "circumstances of loss", "observations & findings",
    } or bool(re.search(r"\{\{[^}]+\}\}|\{[a-z_]+\}|\[\[[a-z_]+\]\]|"
                        r"<\s*(?:insert|placeholder|narrative)\b", value, re.I)))


def incomplete_prose(text):
    """Completion predicate; keep the original text available for manual review."""
    return unusable(text) or bool(re.search(
        r"\b(?:and|because|due to|subject to|including|such as|the|of|to)\s*$",
        str(text or ""), re.I))


def assess(text, pkg):
    """Yield (code, section, detail, evidence) for materially supported sections.

    Package entries retain source/authority, including reported/unverified items.
    Their mention is required as qualified information, never as verified damage.
    Optional sections without evidence are deliberately outside this check.
    """
    inventory = [r for r in list(pkg.get("inventory") or []) + list(pkg.get("other_damage") or [])
                 if isinstance(r, dict) and r.get("item") and r.get("document")]
    chronology = [r for r in pkg.get("chronology") or [] if isinstance(r, dict)
                  and r.get("document") and not re.search(r"survey|statement dated|assigned|intimat", r.get("event", ""), re.I)]
    survey = [r for r in (pkg.get("survey") or {}).get("records") or [] if r.get("reliable")]
    support = {"circumstances": chronology, "nature": inventory, "observations": survey}
    for section, evidence in support.items():
        if evidence and unusable(text.get(section)):
            yield ("EVIDENCE_SUPPORTED_NARRATIVE_MISSING", section,
                   "Source evidence exists but this section is blank, a placeholder or a heading only. "
                   "Prepare the section or document the intentional manual completion decision.", evidence)
        elif evidence and re.search(r"\b(?:and|because|due to|subject to|including|such as|the|of|to)\s*$",
                                    str(text.get(section) or ""), re.I):
            yield ("NARRATIVE_ENDS_INCOMPLETE", section,
                   "The section ends with an unfinished clause. Review the provider result and complete it from evidence.", evidence)
    if not unusable(text.get("observations")) and inventory and survey:
        from backend.rag.fire_evidence import _words
        # A generic 'we inspected the premises' omits every technical finding.
        observed = [r for r in inventory if r.get("kind") == "our survey record" and r.get("condition")]
        if observed and not any(_words(r["item"]) & _words(text["observations"]) for r in observed):
            yield ("TECHNICAL_FINDINGS_NOT_NARRATED", "observations",
                   "The survey record contains item-specific physical findings, but none of their subjects "
                   "is represented in Observations & Findings. Review the technical findings.", observed)
    if not unusable(text.get("nature")):
        from backend.rag.fire_evidence import _words, _covered
        # Word coverage tolerates casing/plurals through the same matcher the
        # existing affected-item audit uses. Never discard the actual narrative.
        narrated = [_words(text["nature"])]
        seen = set()
        for row in inventory:
            words = _words(row["item"])
            name = str(row["item"])
            category_covered = (row.get("property_kind") == "book_stock" and bool(
                re.search(r"\bbooks?\b", text["nature"], re.I)))
            if words and name not in seen and not category_covered and not _covered(words, narrated):
                seen.add(name)
                yield ("DAMAGE_ITEM_NOT_NARRATED", "nature",
                       "Review whether Nature & Extent accounts for '%s' and its recorded condition/verification status."
                       % name, [row])
    if not unusable(text.get("circumstances")):
        from backend.rag import narrative_guard as NG
        for row in chronology:
            dates = set(NG.dates_in(row.get("value", "")))
            times = NG._clock_times(row.get("value", ""))
            if ((dates and not dates.intersection(NG.dates_in(text["circumstances"])))
                    or (times and not times.intersection(NG._clock_times(text["circumstances"])) )):
                yield ("INCIDENT_EVENT_NOT_NARRATED", "circumstances",
                       "Review missing incident chronology: %s (%s)." % (row.get("event"), row.get("value")), [row])
