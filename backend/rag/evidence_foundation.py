"""Global Evidence Foundation v1 -- the EvidenceFact contract (pure, deterministic).

An EvidenceFact is ONE value one source states, with where it stands (document, source
hash, page / sheet / cell / row), how it was read (method, parser / schema / rules
versions) and what it depends on (`dependency_fingerprint`). Facts never decide: two
readings of one key from different sources share a `conflict_group` and both stay; a
manual / API value is carried as an override REFERENCE and outranks every documentary
fact when the store is read (`resolve`), never by rewriting one.

v1 is a SHADOW: nothing in the report path reads it. No I/O here.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional

EVIDENCE_SCHEMA_VERSION = "gef-1"
RULES_VERSION = "gef-rules-1"

# verification states (ordered weakest -> strongest is NOT implied; each is its own fact)
UNVERIFIED = "UNVERIFIED"              # read by a model / OCR, not checked
SOURCE_EXACT = "SOURCE_EXACT"          # read deterministically from the source's own text / cell
CONFLICTING = "CONFLICTING"
MANUAL = "MANUAL"                      # surveyor edit (authoritative)
API = "API"                            # case record (authoritative)
APPROVED = "SURVEYOR_APPROVED"         # explicit approval (authoritative)
AUTHORITATIVE = (API, MANUAL, APPROVED)


def _h(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def dependency_fingerprint(source_hash: str, parser_version: str,
                           schema_version: str = EVIDENCE_SCHEMA_VERSION,
                           rules_version: str = RULES_VERSION, *extra: str) -> str:
    """Everything a fact was derived from: a change in any of them stales it, nothing else does."""
    return _h(source_hash, parser_version, schema_version, rules_version, *extra)


_DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y")
# a currency is a PRINTED marker, never inferred; codes only -- no conversion exists in v1
_CURRENCIES = ((r"rs\.?|inr|₹", "INR"), (r"usd|us\$|\$", "USD"), (r"eur|€", "EUR"), (r"gbp|£", "GBP"))
CURRENCY_CODES = tuple(code for _, code in _CURRENCIES)
_NUM = r"-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|-?\d+(?:\.\d+)?"
_UNIT_RE = re.compile(r"^(%s)\s*(%%|[A-Za-z][A-Za-z.²³/]{0,11})$" % _NUM)


def _number(body: str) -> Optional[str]:
    if re.fullmatch(_NUM, body):
        try:
            return _plain(Decimal(body.replace(",", "")))
        except InvalidOperation:
            return None
    return None


def normalize(value: Any) -> Dict[str, Any]:
    """{normalized_value, value_type, unit}. A date is ISO, a number a plain decimal string
    (never float formatting); a currency only from a PRINTED marker (Rs. / INR / ₹ -> INR,
    USD / $, EUR / €, GBP / £); '12 kg' is a quantity with unit 'kg' ('7.5 HP' -> 'hp',
    '12 Nos.' -> 'nos'), '18%' a number with unit '%'. Nothing is converted. Text that is
    not cleanly one of those stays text."""
    if isinstance(value, bool):
        return dict(normalized_value=str(value).lower(), value_type="boolean", unit="")
    if isinstance(value, datetime):
        if value.time() == datetime.min.time():
            return dict(normalized_value=value.date().isoformat(), value_type="date", unit="")
        return dict(normalized_value=value.isoformat(), value_type="datetime", unit="")
    if isinstance(value, date):
        return dict(normalized_value=value.isoformat(), value_type="date", unit="")
    if isinstance(value, (int, Decimal)) or (isinstance(value, float) and value == value):
        return dict(normalized_value=_plain(Decimal(str(value))), value_type="number", unit="")
    text = str(value if value is not None else "").strip()
    if not text:
        return dict(normalized_value="", value_type="empty", unit="")
    # every _DATE_FORMATS entry opens with a digit (%d / %Y) and carries a '-', '/', '.' or whitespace separator: text
    # without both can match none of them, so strptime is not tried (P2.4: six formats overflow strptime's five-entry
    # regex cache, which then recompiles on almost every attempt). The result is unchanged.
    if text[0].isdigit() and any(c in "-/." or c.isspace() for c in text):
        for fmt in _DATE_FORMATS:
            try:
                return dict(normalized_value=datetime.strptime(text, fmt).date().isoformat(),
                            value_type="date", unit="")
            except ValueError:
                pass
    body = re.sub(r"/-$", "", text).strip()
    for pat, code in _CURRENCIES:
        m = re.fullmatch(r"(?:%s)\s*(.+?)|(.+?)\s*(?:%s)" % (pat, pat), body, re.I)
        n = _number((m.group(1) or m.group(2)).strip()) if m else None
        if n is not None:
            return dict(normalized_value=n, value_type="money", unit=code)
    n = _number(body)
    if n is not None:
        return dict(normalized_value=n, value_type="number", unit="")
    m = _UNIT_RE.match(body)
    if m and _number(m.group(1)) is not None:
        unit = m.group(2).lower().rstrip(".").replace(".", "")
        return dict(normalized_value=_number(m.group(1)),
                    value_type="number" if unit == "%" else "quantity", unit=unit)
    return dict(normalized_value=re.sub(r"\s+", " ", text), value_type="text", unit="")


def _plain(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return s if s not in ("-0",) else "0"


@dataclass
class Locator:
    page: Optional[int] = None
    sheet: str = ""
    cell: str = ""
    row: Optional[int] = None
    region: str = ""
    column: Optional[int] = None
    logical_document_position: Optional[int] = None
    verified_page: Optional[int] = None
    source_cell: str = ""
    page_kind: str = ""


@dataclass
class EvidenceFact:
    claim_id: str
    fact_key: str
    value: Any
    source_document: str
    source_hash: str
    extraction_method: str
    parser_version: str
    source_role: List[str] = field(default_factory=list)
    locator: Locator = field(default_factory=Locator)
    source_excerpt: str = ""
    confidence: Optional[float] = None
    verification_state: str = UNVERIFIED
    override_ref: Optional[Dict[str, Any]] = None
    provenance_chain: List[str] = field(default_factory=list)
    created_at: str = ""
    # filled by finalize()
    normalized_value: str = ""
    value_type: str = ""
    unit: str = ""
    evidence_schema_version: str = EVIDENCE_SCHEMA_VERSION
    rules_version: str = RULES_VERSION
    conflict_group: str = ""
    dependency_fingerprint: str = ""
    fact_id: str = ""
    raw_text: str = ""
    printed_scale: Optional[int] = None
    entity_id: str = ""
    source_record_id: str = ""
    extraction_dependency: str = ""

    def finalize(self) -> "EvidenceFact":
        n = normalize(self.value)
        self.normalized_value = n["normalized_value"]
        self.value_type = n["value_type"]
        self.unit = self.unit or n["unit"]
        if self.value_type == "number" and self.unit in CURRENCY_CODES:
            self.value_type = "money"     # a bare figure the adapter knows is a currency
        self.dependency_fingerprint = dependency_fingerprint(
            self.source_hash, self.parser_version, self.evidence_schema_version, self.rules_version)
        if self.extraction_dependency:
            self.dependency_fingerprint = _h(self.dependency_fingerprint, self.extraction_dependency)
        # identity: WHICH source record states WHAT -- never a timestamp or runtime state
        self.fact_id = _h(self.claim_id, self.fact_key, self.source_document, self.source_hash,
                          self.extraction_method, canonical_json({k: v for k, v in asdict(self.locator).items()
                              if k not in ("column", "logical_document_position", "verified_page", "source_cell", "page_kind") or v not in (None, "")}),
                          self.value_type, self.normalized_value, self.unit)[:32]
        if self.source_record_id:
            self.fact_id = _h(self.fact_id, self.source_record_id)[:32]
        if not isinstance(self.value, (str, int, float, bool)) and self.value is not None:
            self.value = n["normalized_value"]   # keep the record JSON-plain
        return self

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "EvidenceFact":
        d = dict(d)
        d["locator"] = Locator(**(d.get("locator") or {}))
        return cls(**d)


def evidence_key(f: "EvidenceFact") -> tuple:
    """What a fact SAYS: (type, value, unit). '12' INR and '12' USD, '12 kg' and '12 nos',
    a number and a date are different evidence; no conversion exists in v1."""
    return (f.value_type, f.normalized_value, f.unit)


def _has_value(f: "EvidenceFact") -> bool:
    return f.value_type != "empty" and f.normalized_value != ""


def assign_conflicts(facts: List[EvidenceFact]) -> List[EvidenceFact]:
    """SCALAR readings of one key (per claim) that say different things (`evidence_key`) get
    one shared `conflict_group` and the state CONFLICTING -- all kept, no winner. An empty
    reading is no disagreement. Equal readings stay as they were."""
    by_key: Dict[tuple, List[EvidenceFact]] = {}
    for f in facts:
        # authoritative values outrank; a table row is one row of many (rows of one key
        # differ by design and cannot be aligned across documents): neither is a conflict
        if f.verification_state in AUTHORITATIVE or "table_row" in f.provenance_chain:
            continue
        by_key.setdefault((f.claim_id, f.fact_key), []).append(f)
    for (claim, key), group in by_key.items():
        said = sorted({evidence_key(f) for f in group if _has_value(f)})
        cg = _h(claim, key, canonical_json(said))[:16] if len(said) > 1 else ""
        for f in group:
            f.conflict_group = cg
            if cg and _has_value(f):
                f.verification_state = CONFLICTING
    return facts


def serialize(facts: Iterable[EvidenceFact], timestamps: bool = True) -> str:
    """Deterministic: the same facts in any order serialize to the same bytes (a total order:
    fact_id, then the whole record). `timestamps=False` drops `created_at` -- the content
    comparison of two builds made at different times."""
    rows = []
    for f in facts:
        d = f.to_dict()
        if not timestamps:
            d.pop("created_at", None)
        rows.append(d)
    return canonical_json(sorted(rows, key=lambda d: (d["fact_id"], canonical_json(d))))


_AUTH_ORDER = {API: 0, MANUAL: 1, APPROVED: 2}


def resolve(facts: Iterable[EvidenceFact], key: str) -> Dict[str, Any]:
    """{status, value, unit, value_type, fact, facts}: what the evidence says about ONE key --
    never a guess. AUTHORITATIVE (API > manual > approved, applied HERE, never by rewriting a
    document fact), VERIFIED (every non-empty reading says the same and one was read exactly
    from source), UNVERIFIED (the same, none source-exact), CONFLICTING (readings differ in
    value, type or unit), MISSING (no non-empty reading). The selected fact is deterministic:
    source-exact first, then fact_id. An empty reading is never selected."""
    group = [f for f in facts if f.fact_key == key]
    auth = sorted((f for f in group if f.verification_state in AUTHORITATIVE),
                  key=lambda f: (_AUTH_ORDER[f.verification_state], f.fact_id))
    if auth:
        top = auth[0]
        return dict(status="AUTHORITATIVE", value=top.value, unit=top.unit, value_type=top.value_type,
                    fact=top, facts=group)
    valued = [f for f in group if _has_value(f)]
    said = {evidence_key(f) for f in valued}
    if not said:
        return dict(status="MISSING", value=None, unit="", value_type="", fact=None, facts=group)
    if len(said) > 1:
        return dict(status="CONFLICTING", value=None, unit="", value_type="", fact=None, facts=group)
    top = sorted(valued, key=lambda f: (f.verification_state != SOURCE_EXACT, f.fact_id))[0]
    return dict(status="VERIFIED" if top.verification_state == SOURCE_EXACT else "UNVERIFIED",
                value=top.value, unit=top.unit, value_type=top.value_type, fact=top, facts=group)


# ── raw markup in plain-text report fields (05462 `<td>` shape) ─────────────────
_TAG_RE = re.compile(r"</?\s*(td|tr|th|table|tbody|thead|br|div|span|p|b|i|u|li|ul|ol|font|img)\b[^>]*>",
                     re.I)
_ESCAPED_RE = re.compile(r"&lt;\s*/?\s*(td|tr|th|table|br|div|span|p)\b", re.I)
_ENTITY_RE = re.compile(r"&(nbsp|amp|lt|gt|quot);", re.I)
_MD_TABLE_RE = re.compile(r"^\s*\|.*\|\s*$\n^\s*\|\s*:?-{3,}", re.M)


def detect_raw_markup(text: Any, allowed_tags: Iterable[str] = ("b",)) -> List[Dict[str, str]]:
    """Structural markup in text meant to print as plain Word prose: [{kind, match}].
    Pure detection -- the text is never changed. `allowed_tags`: inline tags the renderer
    itself interprets (the Regarding block's <b>)."""
    if not isinstance(text, str) or not text:
        return []
    allowed = {t.lower() for t in allowed_tags}
    out = []
    for m in _TAG_RE.finditer(text):
        if m.group(1).lower() not in allowed:
            out.append(dict(kind="HTML_TAG", match=m.group(0)))
    out += [dict(kind="ESCAPED_HTML", match=m.group(0)) for m in _ESCAPED_RE.finditer(text)]
    out += [dict(kind="HTML_ENTITY", match=m.group(0)) for m in _ENTITY_RE.finditer(text)]
    out += [dict(kind="MARKDOWN_TABLE", match=m.group(0)[:40]) for m in _MD_TABLE_RE.finditer(text)]
    return out


def markup_findings(fields: Dict[str, Any], keys: Optional[Iterable[str]] = None,
                    prov: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """[{field, source, reason, matches}] over the plain-text fields of a report. `keys`
    defaults to every non-underscore string field; JSON payloads ('[' / '{') are skipped."""
    prov = prov or {}
    out = []
    for k in sorted(keys if keys is not None else fields):
        v = fields.get(k)
        if str(k).startswith("_") or not isinstance(v, str) or v.lstrip()[:1] in ("[", "{"):
            continue
        hits = detect_raw_markup(v)
        if hits:
            out.append(dict(field=k, source=str((prov.get(k) or {}).get("source") or ""),
                            reason="RAW_MARKUP_IN_PLAIN_TEXT", matches=hits))
    return out
