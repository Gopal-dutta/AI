"""What business is the insured in?

The insured's business is a fact about the INSURED. It is never the report's
project type: a Solar / WTG / Erection classification says what kind of risk was
surveyed, not what trade the insured carries on, and deriving one from the other
is how an appliance manufacturer ends up described as a power generator.

Evidence order (the caller owns 1 and 2 and only reaches this module when both
are blank):

  1. what the case documents state about the insured's trade
  2. trusted structured case/API data that actually describes the business
  3. a public web lookup of the insured's own name — this module
  4. nothing: no description is written, and none is invented

What comes back here is UNCONFIRMED reference material. It may only support the
line of business; it is never evidence for a policy, coverage or claim fact.
Disabled by default. Enable explicitly with INSURED_BUSINESS_WEB_LOOKUP=true.
"""
from __future__ import annotations

import logging
import os
import re
from functools import lru_cache

log = logging.getLogger(__name__)

_MAX_CHARS = 320          # about two printed lines
_TIMEOUT_S = 6.0

# Company-form words carry no identity, so they are ignored when checking that a
# search result is actually about this insured.
_GENERIC = {
    "private", "pvt", "limited", "ltd", "llp", "inc", "incorporated", "company",
    "co", "corp", "corporation", "india", "indian", "the", "and", "of", "&",
    "enterprises", "industries", "group", "holdings", "international", "global",
    "services", "solutions", "systems", "technologies", "ventures", "trading",
}

_CONTACT_RE = re.compile(
    r"https?://|www\.|@|\b(?:tel|phone|fax|contact|e-?mail|address|helpline|"
    r"toll[- ]free|customer care)\b", re.I)
_MARKETING_RE = re.compile(
    r"\b(?:leading|world[- ]class|best[- ]in[- ]class|premier|renowned|trusted|"
    r"one[- ]stop|state[- ]of[- ]the[- ]art|award[- ]winning|our mission|"
    r"our vision|founded in|established in|since \d{4})\b", re.I)


def _tokens(name: str) -> set:
    return {t for t in re.findall(r"[a-z0-9]+", (name or "").lower())
            if len(t) > 2 and t not in _GENERIC}


def _is_about(name: str, text: str) -> bool:
    """A result is usable only when it is demonstrably about THIS insured."""
    want = _tokens(name)
    if not want:
        return False
    got = _tokens(text)
    return len(want & got) >= min(2, len(want))


def _condense(text: str) -> str:
    """Keep the business description, drop marketing, history and contacts."""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+", (text or "").strip()):
        s = sent.strip()
        if not s or _CONTACT_RE.search(s) or _MARKETING_RE.search(s):
            continue
        out.append(s)
        if len(" ".join(out)) >= _MAX_CHARS:
            break
    s = " ".join(out).strip()
    return s[:_MAX_CHARS].rsplit(" ", 1)[0].rstrip(" ,;") + "." if len(s) > _MAX_CHARS else s


def _web_lookup(name: str) -> str:
    """Public search for the insured's own name. Never raises, "" on any
    failure. Swap-in point for a different provider — no caller changes."""
    try:
        import httpx
        r = httpx.get("https://api.duckduckgo.com/",
                      params={"q": f"about {name} company business",
                              "format": "json", "no_html": 1,
                              "skip_disambig": 1},
                      timeout=_TIMEOUT_S)
        d = r.json() if r.status_code == 200 else {}
    except Exception as e:                      # network, DNS, JSON, anything
        log.debug("insured business lookup failed: %s", e)
        return ""
    # The abstract (encyclopaedic or the site's own description) first, then the
    # first search result — which for a company query is usually its own site.
    cands = [str(d.get("AbstractText") or "")]
    for res in (d.get("Results") or [])[:3]:
        if isinstance(res, dict):
            cands.append(str(res.get("Text") or ""))
    for c in cands:
        if c.strip():
            return c.strip()
    return ""


@lru_cache(maxsize=256)
def lookup_insured_business(insured_name: str) -> str:
    """<= ~2 lines describing the insured's business, or "" when unsupported."""
    if os.getenv("INSURED_BUSINESS_WEB_LOOKUP", "false").strip().lower() not in (
            "1", "true", "yes"):
        return ""
    name = re.sub(r"^\s*m/?s\.?\s+", "", str(insured_name or ""),
                  flags=re.I).strip().split("\n")[0].strip(" ,.")
    if len(name) < 4 or not _tokens(name):
        return ""
    found = _web_lookup(name)
    # A result that is not demonstrably about THIS insured is not evidence,
    # whatever produced it — the guard sits here, not in the provider.
    if not found or not _is_about(name, found):
        return ""
    return _condense(found)


if __name__ == "__main__":  # self-check — no network, mocked provider
    # Production defaults to OFF. Enable explicitly for this stubbed opt-in
    # check; the stub is never allowed to reach the network.
    _old_flag = os.environ.get("INSURED_BUSINESS_WEB_LOOKUP")

    def _stub(fn):
        globals()["_web_lookup"] = fn
        lookup_insured_business.cache_clear()

    # Omitted configuration must stay OFF.
    os.environ.pop("INSURED_BUSINESS_WEB_LOOKUP", None)
    _stub(lambda n: (_ for _ in ()).throw(AssertionError("default lookup must be off")))
    assert lookup_insured_business("Acme Widget Manufacturing Pvt Ltd") == ""

    # Explicit opt-in is allowed, still through the stub only.
    os.environ["INSURED_BUSINESS_WEB_LOOKUP"] = "true"
    _stub(lambda n: (
        "Acme Widget Manufacturing Private Limited manufactures industrial "
        "widgets and gearboxes for the automotive sector. Contact us at "
        "www.acme.example or +91 22 1234 5678. We are a leading supplier."))
    got = lookup_insured_business("M/s Acme Widget Manufacturing Pvt Ltd")
    assert "widgets and gearboxes" in got, got
    assert "www." not in got and "leading" not in got, got
    _stub(lambda n: "Zenith Cricket Club won the 1994 county final.")
    assert lookup_insured_business("Acme Widget Manufacturing Pvt Ltd") == ""
    os.environ["INSURED_BUSINESS_WEB_LOOKUP"] = "false"
    lookup_insured_business.cache_clear()
    assert lookup_insured_business("Acme Widget Manufacturing Pvt Ltd") == ""
    if _old_flag is None:
        os.environ.pop("INSURED_BUSINESS_WEB_LOOKUP", None)
    else:
        os.environ["INSURED_BUSINESS_WEB_LOOKUP"] = _old_flag
    lookup_insured_business.cache_clear()
    print("business_lookup self-check OK")
