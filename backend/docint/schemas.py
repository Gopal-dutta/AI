"""DOCINT core schemas (DOCINT-1A). Pure dataclasses, JSON-plain via `to_dict`.

Every value DOCINT reports carries a SourceRef (document, content hash, page / sheet /
table / row / column / cell / line, extraction method, excerpt). A value that could not
be read reliably has a status that says so (UNRESOLVED / CONFLICT / REQUIRES_REVIEW);
nothing is filled to complete a record.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

# docint-1.3 (P2.1): facts carry `source_provenance`; the card carries `native_cells`, `representations`,
# `summary_correspondence` and `provenance_summary`; tables carry `quality.header_hierarchy` (all additive)
# docint-1.4 (P2.2): the card carries `full_extraction.native_sheets` (per-sheet facts + merge index), compact fact
# provenance (registry references) and the workbook representation (`workbook`, `full_extraction.workbook`)
# docint-1.5 (P2.3): the card carries `logical_units` (compact) and `full_extraction.logical_units` (spans, membership
# index, signals); a unit's own invoice readings reference card facts (additive; the document-level reading unchanged)
DOCINT_SCHEMA_VERSION = "docint-1.5"
# bump when an extractor's OUTPUT changes for the same input: stales the per-document cache
# rules 1.21 (DOCINT-P2.1): additive provenance / header structure; every P1 authority rule is unchanged
# rules 1.22 (DOCINT-P2.1 closure): formula reference classes; stored empty strings kept in the native registry
# rules 1.23 (DOCINT-P2.1 conservative closure): a worksheet qualifier is internal by the sheet list, external only by
# explicit syntax (a file-like name alone decides neither); a defined name's dependency is kept apart from its
# registration (external target -> external, unestablished -> null); a vertical merge is a column's own label only
# when the leaf row's native cell lies inside the native merge range; a single-column merge is alignment (CANDIDATE)
# rules 1.24 (DOCINT-P2.2): stored-cell worksheet traversal, merge anchor + range (no covered-coordinate records),
# stable structural mapping identity, the multi-sheet / multi-table workbook representation, worksheet role candidates,
# region relationships, formula dependency candidates and summary correspondence -- structure and candidates only; every
# P1 restriction (LINE_ARITHMETIC_AUTHORITY_RESTRICTED, DOCUMENT_WIDE_AUTHORITY_RESTRICTED) is unchanged
# rules 1.25 (DOCINT-P2.2 targeted closure): a structured reference's target is the native table section x column its
# selector names (#Headers / #Data / #Totals / #All / current row / column ranges); table identity alone never
# establishes a target range -- an unsupported, absent or out-of-context selector is UNRESOLVED with the table range,
# selector and candidates kept, never a bounding rectangle; only ESTABLISHED edges become dependencies, relationships or
# summary references. Every xlsx reader path honours GRID_POSITION_BUDGET before allocation: the dense fallback is
# refused (RESOURCE_LIMITED, sheet inventory kept, nothing read or invented) when its preflight exceeds the budget or
# cannot be established; the budget is a card cache dependency
# rules 1.26 (DOCINT-P2.2 final geometry closure): a native table definition is validated before any structured-reference
# target is calculated (range syntax / order / worksheet bounds, header and totals counts non-negative and within the
# table height without overlap, one distinct named column per native column, declared counts / ids, a unique name);
# an inconsistent definition establishes NO target (TABLE_DEFINITION_NOT_ESTABLISHED, metadata kept as declared, never
# repaired, clamped or defaulted); every calculated target must lie inside the table, its validated section and its
# selected columns before it is ESTABLISHED (TARGET_CONTAINMENT_NOT_ESTABLISHED otherwise)
# rules 1.27 (DOCINT-P2.3): logical document units -- boundaries ESTABLISHED / CANDIDATE / UNRESOLVED from source
# signals, never from a page / table / sheet change alone; each invoice unit parsed over its own source only; ONE
# containment check (`units.contain`) for every ESTABLISHED membership; P1 authority restrictions unchanged
DOCINT_RULES_VERSION = "docint-rules-1.27"

# P2.1 locator kinds: WHERE a reading's locator points. Only WORKSHEET_CELL / CSV_FIELD / DOCX_TABLE_CELL are native
# source coordinates; a text line, a text-table cell id or a ruled-PDF table index is an extraction position and is
# never presented as a worksheet row / column.
WORKSHEET_CELL = "WORKSHEET_CELL"
WORKSHEET_TEXT_MIRROR_LINE = "WORKSHEET_TEXT_MIRROR_LINE"
CSV_FIELD = "CSV_FIELD"
CSV_TEXT_MIRROR_LINE = "CSV_TEXT_MIRROR_LINE"
DOCX_TABLE_CELL = "DOCX_TABLE_CELL"
DOCX_TEXT_LINE = "DOCX_TEXT_LINE"
PDF_RULED_TABLE_CELL = "PDF_RULED_TABLE_CELL"
PDF_TEXT_LINE = "PDF_TEXT_LINE"
OCR_TEXT_LINE = "OCR_TEXT_LINE"
TEXT_TABLE_CELL = "TEXT_TABLE_CELL"
TEXT_LINE = "TEXT_LINE"
NATIVE_LOCATOR_KINDS = frozenset({WORKSHEET_CELL, CSV_FIELD, DOCX_TABLE_CELL})

# value / finding states
SOURCE_EXACT = "SOURCE_EXACT"          # read deterministically from the document's own text / cell
LAYOUT_INFERRED = "LAYOUT_INFERRED"    # text exact, its ROLE inferred from layout (review)
DERIVED = "DERIVED"                    # computed from located facts (cites them)
UNRESOLVED = "UNRESOLVED"
CONFLICT = "CONFLICT"
REQUIRES_REVIEW = "REQUIRES_REVIEW"

# arithmetic check states
PASS = "PASS"
PASS_ROUNDED = "PASS_ROUNDED"          # differs only by the printed rounding of the stated value
MISMATCH = "MISMATCH"
NOT_CHECKABLE = "NOT_CHECKABLE"


def sha(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


@dataclass
class SourceRef:
    document: str
    source_hash: str
    method: str = ""                    # native_pdf / ocr_cache / docx / xlsx / txt
    page: Optional[int] = None
    sheet: str = ""
    table_id: str = ""
    row: Optional[int] = None
    column: Optional[int] = None
    cell: str = ""                      # A1 (xlsx) / t1r2c3 (docx, text tables)
    line: Optional[int] = None
    excerpt: str = ""
    logical_document_position: Optional[int] = None
    verified_page: Optional[int] = None
    source_cell: str = ""
    page_kind: str = "UNVERIFIED"
    character_start: Optional[int] = None
    character_end: Optional[int] = None

    def key(self) -> str:
        d = asdict(self)
        d.pop("excerpt")
        # Optional locators leave legacy identities unchanged when absent.
        for key in ('character_start','character_end'):
            if d[key] is None:
                d.pop(key)
        return canonical_json(d)


@dataclass
class TableCell:
    row: int
    col: int
    text: str
    ref: SourceRef
    value: Any = None                   # typed value when the source holds one (xlsx)
    status: str = SOURCE_EXACT
    number_format: str = ""
    source_value_type: str = ""
    semantic_header: str = ""
    raw_text: str = ""
    logical_row: Optional[int] = None   # a wrapped continuation line: the row it continues
    review_reason: str = ""             # why an exact cell's semantic placement is unproved
    # Semantic authority, separate from physical certainty (`status`): SUPPORTED (the header it sits
    # under is proved), REVIEW (placed, but its row is sparse / wrapped), UNRESOLVED (placement unproved:
    # `semantic_header` is then EMPTY and `candidate_header` names the physical column label only), or ''
    # (the table has no header).
    semantic_status: str = ""
    candidate_header: str = ""
    # Structural span (P1 structural closure): the number of source columns this cell PROVABLY occupies -- 1 an
    # unmerged cell of a format that can express a merge (xlsx, docx, html, ruled PDF table) or has no merge at all
    # (CSV / pipe / markdown fields), n an explicit merge / colspan; None when the representation cannot say
    # (whitespace-aligned text). Source representation only, never a meaning.
    col_span: Optional[int] = None


@dataclass
class ExtractedTable:
    table_id: str
    document: str
    source_hash: str
    kind: str                           # xlsx / docx / markdown / html / pipe / aligned
    page: Optional[int] = None
    sheet: str = ""
    header_row: Optional[int] = None    # index into rows
    rows: List[List[TableCell]] = field(default_factory=list)
    quality: Dict[str, Any] = field(default_factory=dict)

    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return max((len(r) for r in self.rows), default=0)

    def header(self) -> List[str]:
        return [c.text for c in self.rows[self.header_row]] if self.header_row is not None else []

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["n_rows"], d["n_cols"] = self.n_rows, self.n_cols
        # XLSX cells can contain dates/times/Decimals. Keep their type metadata
        # while making the full extraction safe for the existing JSON cache.
        return json.loads(canonical_json(d))


@dataclass
class DocumentFact:
    """ONE value one document states, located. `fact_id` is identity (what + where), never
    a timestamp."""
    document: str
    source_hash: str
    key: str
    value: Any
    ref: SourceRef
    status: str = SOURCE_EXACT
    normalized: str = ""
    value_type: str = ""
    unit: str = ""
    basis: str = ""                     # how the role was decided (label text / layout rule)
    fact_id: str = ""
    raw_text: str = ""
    printed_scale: Optional[int] = None
    raw_label: str = ""
    semantic_role: str = ""
    tax_treatment: str = ""
    # Semantic authority of a TABLE-CELL fact (its cell's `semantic_status`: SUPPORTED / REVIEW / UNRESOLVED,
    # '' = no header). Physical certainty stays `status`; never part of identity.
    semantic_status: str = ""

    def finalize(self) -> "DocumentFact":
        from backend.rag.evidence_foundation import normalize
        if not self.raw_text:
            self.raw_text = str(self.value)
        if not self.value_type:
            n = normalize(self.value)
            self.normalized, self.value_type = n["normalized_value"], n["value_type"]
            self.unit = self.unit or n["unit"]
        self.fact_id = sha(self.document, self.source_hash, self.key, self.ref.key(),
                           self.value_type, self.normalized, self.unit)[:24]
        return self

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ArithmeticCheck:
    check: str                          # LINE_QTY_X_RATE / LINE_TAX / SUBTOTAL / GRAND_TOTAL ...
    scope: str                          # "line 3" / "document"
    status: str
    formula: str = ""
    expected: str = ""                  # Decimal as plain string
    stated: str = ""
    difference: str = ""
    inputs: List[str] = field(default_factory=list)   # DocumentFact ids: math_inputs + targets
    note: str = ""
    math_inputs: List[str] = field(default_factory=list)  # the calculation's mathematical contributors only
    targets: List[str] = field(default_factory=list)      # the stated value(s) the result is compared with
    context: List[str] = field(default_factory=list)      # treatment / applicability evidence, never a number used
    depends_on: List[str] = field(default_factory=list)   # check_ids of upstream checks whose contradiction invalidates this one
    check_id: str = ""                  # unique within the document: scope:check[@target fact id]
    # Calculation authorization (invoice.calculation_authorization): the scope this check verifies and
    # whether its material input set was supported (AUTHORIZED / INCOMPLETE / UNRESOLVED / CONTRADICTED /
    # NOT_APPLICABLE), with the blocker codes that withheld it.
    authorization: Dict[str, Any] = field(default_factory=dict)
    # rules 1.11: a comparison the gate withheld, kept as an UNVERIFIED diagnostic (figures, facts, coverage,
    # restriction) -- never an outcome or an authority (`invoice._record_diagnostic`)
    diagnostic: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Classification:
    primary: str                        # a taxonomy class, or UNRESOLVED
    category: str
    confidence: float
    status: str                         # CLASSIFIED / REQUIRES_REVIEW / UNRESOLVED
    alternatives: List[Dict[str, Any]] = field(default_factory=list)
    basis: List[str] = field(default_factory=list)
    review_required: bool = False
    filename_hint: str = ""             # provenance only: a file name is never evidence
