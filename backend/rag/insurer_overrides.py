"""Insurer address overrides — institutional knowledge layer.

The policy and intimation documents typically contain the insurer's REGISTERED
office (e.g. Pune for Bajaj). But AKG correspondence goes to a regional
claims-handling branch that is NOT named in any document. This module loads
backend/data/insurer_overrides.json and provides a simple lookup so reports
use the right address per insurer.

This is a deterministic override layer — not "AI learning". Edit the JSON file
to add or change mappings. Effect is global across all reports.
"""
from __future__ import annotations
import json, os, re, logging
from typing import Optional, Dict

log = logging.getLogger(__name__)

_CACHE: Optional[Dict[str, dict]] = None


def _path() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(here, "..", "data", "insurer_overrides.json")


def _load() -> Dict[str, dict]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        with open(_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        log.debug("insurer_overrides load failed: %s", e)
        data = {}
    # Drop documentation key
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    _CACHE = data
    return data


def lookup_insurer(insurer_text: str) -> Optional[Dict[str, str]]:
    """Return {'name': ..., 'address': ...} if the insurer matches a known
    override; else None. Matching is by case-insensitive substring on the
    extracted insurer text (which may be 'M/s. Bajaj General Insurance Limited
    (Formerly known as Bajaj Allianz...').
    """
    if not insurer_text:
        return None
    overrides = _load()
    if not overrides:
        return None
    txt = insurer_text.lower()
    # Check each key (e.g. "bajaj", "icici lombard") as substring
    for key, val in overrides.items():
        if key.lower() in txt:
            # Skip placeholder addresses
            addr = (val.get("address") or "").strip()
            if "Add the regional" in addr:
                continue
            return {"name": val.get("name", "").strip(),
                    "address": addr}
    return None


def apply_insurer_override(fields: Dict[str, str]) -> Dict[str, str]:
    """If an insurer override is found, replace fields['insurer'] with the
    override's name + address. Original extracted insurer text is preserved
    in fields['insurer_extracted'] for audit.
    """
    cur = fields.get("insurer", "")
    if not cur:
        return fields
    match = lookup_insurer(cur)
    if not match:
        return fields
    new_val = match["name"] + ("\n" + match["address"] if match["address"] else "")
    if new_val.strip() != cur.strip():
        fields["insurer_extracted"] = cur  # for audit
        fields["insurer"] = new_val
    return fields


def reload_overrides() -> None:
    """Force re-read of the JSON file (useful after edits)."""
    global _CACHE
    _CACHE = None
