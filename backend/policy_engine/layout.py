"""S0 — layout and document structure (P2). STRUCTURE ONLY.

    page text (as the pipeline already holds it: pdfplumber text + [TABLE] blocks,
    Sarvam markdown / HTML, flattened OCR)
      -> Page      raw text kept verbatim; blocks tile it losslessly (offsets)
      -> Table     grid recovered from the source encoding, never invented
      -> Cell      p3.t2.r4.c3 with raw + normalised text, bound column header(s),
                   row / left label, caption and heading path
      -> Heading   verbatim, family-agnostic hierarchy (SECTION / 1. / a) / i) ...)
      -> StructuralUnit  lossless partition of the non-noise blocks for later reading
      -> DocumentRole    (roles.py) conservative, signal-based

Nothing here reads a figure's meaning: no sum insured, limit, excess, cover or
applicability decision is made. Recognition hints come from reference data
(backend/data/policy_layout_signals.json) and are labels, never decisions.

Invariants (tested):
  * raw evidence is never altered — normalisation lives in separate `norm` fields
  * the blocks of a page tile its raw text (gaps are whitespace only)
  * a table whose cells do not reconstruct its source text is not a table: it is
    kept as a table_raw_fallback block with STRUCTURE_LOSS
  * duplicated representations are related, never deleted
"""
from __future__ import annotations

import html
import io
import json
import os
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

from backend.policy_engine.model import C, L, _Rec

SIGNALS_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "data", "policy_layout_signals.json")
_SIGNALS: Optional[dict] = None


def signals() -> dict:
    global _SIGNALS
    if _SIGNALS is None:
        with io.open(SIGNALS_PATH, encoding="utf-8") as fh:
            _SIGNALS = json.load(fh)
    return _SIGNALS


# ═════════════════════════════════════════════════════════════════════════════
# Records
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class Cell(_Rec):
    cell_id: str
    page: int
    table_id: str
    row: int
    col: int
    raw: str
    norm: str
    colspan: int = 1
    rowspan: int = 1
    headers: List[str] = L()
    row_label: Optional[str] = None
    left_label: Optional[str] = None
    caption: Optional[str] = None
    heading_path: List[str] = L()
    is_header: bool = False
    is_caption: bool = False
    repeated_header: bool = False


@dataclass
class Table(_Rec):
    table_id: str
    page: int
    fmt: str = C("table_format")
    block_id: str = ""
    n_rows: int = 0
    n_cols: int = 0
    caption: Optional[str] = None
    heading_path: List[str] = L()
    caption_rows: List[int] = L()
    header_rows: List[int] = L()
    cells: List[Cell] = L()
    continued_from: Optional[str] = None
    continues_to: Optional[str] = None
    header_source: Optional[str] = None
    hints: List[str] = L()
    warnings: List[str] = C("layout_warning", None)

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []

    def cell(self, r: int, c: int) -> Optional[Cell]:
        return next((x for x in self.cells if x.row == r and x.col <= c < x.col + x.colspan), None)

    def rows(self) -> List[List[Cell]]:
        out: Dict[int, List[Cell]] = {}
        for x in self.cells:
            out.setdefault(x.row, []).append(x)
        return [sorted(out[r], key=lambda x: x.col) for r in sorted(out)]

    def body_rows(self) -> List[int]:
        skip = set(self.caption_rows) | set(self.header_rows)
        return sorted({x.row for x in self.cells if x.row not in skip and not x.repeated_header})


@dataclass
class Block(_Rec):
    block_id: str
    page: int
    kind: str = C("layout_block_kind")
    start: int = 0
    end: int = 0
    raw: str = ""
    norm: str = ""
    heading_path: List[str] = L()
    table_id: Optional[str] = None
    duplicates: List[str] = L()
    noise_reason: Optional[str] = None


@dataclass
class Heading(_Rec):
    heading_id: str
    page: int
    text: str                              # normalised (mojibake repaired) — for paths
    level: int
    marker: str
    raw: str = ""                          # verbatim source text
    path: List[str] = L()                  # conservative structural path (sibling reading)
    source: str = ""                      # block id or cell id it was read from
    parent_id: Optional[str] = None        # the heading this one sits under in `path`
    parent_relation: str = C("heading_relation", "candidate")
    candidate_parent_id: Optional[str] = None   # an alternative parent the evidence cannot rule out


@dataclass
class Page(_Rec):
    doc_id: str
    page_no: int
    source_kind: str = C("page_source_kind")
    mode: str = C("page_mode")
    raw_text: str = ""
    method: Optional[str] = None
    blocks: List[Block] = L()
    table_ids: List[str] = L()
    heading_paths: List[List[str]] = L()
    warnings: List[str] = C("layout_warning", None)

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []


@dataclass
class StructuralUnit(_Rec):
    unit_id: str
    kind: str = C("layout_unit_kind")
    heading_path: List[str] = L()
    pages: List[int] = L()
    block_ids: List[str] = L()
    table_ids: List[str] = L()
    children: List[str] = L()
    hints: List[str] = L()
    char_count: int = 0
    split_points: List[str] = L()


@dataclass
class DocumentRole(_Rec):
    role: str = C("document_role")
    subrole: Optional[str] = None
    confidence: float = 0.0
    scores: Dict[str, float] = field(default_factory=dict)
    signals: Dict[str, List[str]] = field(default_factory=dict)
    schedule_score: float = 0.0
    candidate_roles: List[str] = C("document_role", None)    # roles the evidence leaves open
    non_policy_signals: int = 0                               # affirmative not-contract evidence

    def __post_init__(self):
        if self.candidate_roles is None:
            self.candidate_roles = []


@dataclass
class LayoutDocument(_Rec):
    doc_id: str
    pages: List[Page] = L()
    tables: List[Table] = L()
    headings: List[Heading] = L()
    units: List[StructuralUnit] = L()
    role: Optional[DocumentRole] = None
    warnings: List[str] = C("layout_warning", None)

    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []

    def table(self, table_id: str) -> Optional[Table]:
        return next((t for t in self.tables if t.table_id == table_id), None)

    def cell(self, cell_id: str) -> Optional[Cell]:
        tid = cell_id.rsplit(".r", 1)[0]
        t = self.table(tid)
        return next((c for c in t.cells if c.cell_id == cell_id), None) if t else None

    def block(self, block_id: str) -> Optional[Block]:
        return next((b for p in self.pages for b in p.blocks if b.block_id == block_id), None)


# ═════════════════════════════════════════════════════════════════════════════
# Text hygiene — separate `norm` only; raw evidence never changes
# ═════════════════════════════════════════════════════════════════════════════
_MOJIBAKE_RE = re.compile(r"(?:Ã.|â€.?|Â)")
_LIGATURES = {"ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl"}
_RUPEE_BT = re.compile(r"`(?=\s*[:\)]|\s*[\d,]+)|\(\s*In\s+`\s*\)", re.I)


def _unmojibake(s: str) -> Tuple[str, bool]:
    if not _MOJIBAKE_RE.search(s):
        return s, False
    try:
        fixed = s.encode("cp1252").decode("utf-8")
        return fixed, fixed != s
    except (UnicodeEncodeError, UnicodeDecodeError):
        out, changed = [], False
        for tok in re.split(r"(\s+)", s):          # repair token by token where possible
            try:
                t2 = tok.encode("cp1252").decode("utf-8") if _MOJIBAKE_RE.search(tok) else tok
            except (UnicodeEncodeError, UnicodeDecodeError):
                t2 = tok
            changed |= t2 != tok
            out.append(t2)
        return "".join(out), changed


def normalize_text(raw: str) -> Tuple[str, bool]:
    """(normalised text, mojibake repaired?) — for matching and display only."""
    s, moj = _unmojibake(raw or "")
    for a, b in _LIGATURES.items():
        s = s.replace(a, b)
    s = re.sub(r"\(cid:\d+\)", " ", s)
    s = _RUPEE_BT.sub(lambda m: "(In ₹)" if m.group(0).lower().startswith("(") else "₹", s)
    s = re.sub(r"(?<=\d)[Oo](?=\d)", "0", s)             # OCR confusables inside digit runs only
    s = re.sub(r"(?<=\d)[lI](?=\d)", "1", s)
    s = re.sub(r"[ \t ]+", " ", s)
    s = re.sub(r" *\n *", "\n", s).strip()
    return s, moj


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


# ═════════════════════════════════════════════════════════════════════════════
# Value-shape and heading recognisers (shape only, never meaning)
# ═════════════════════════════════════════════════════════════════════════════
_VALUE_WORDS = {"yes", "no", "nil", "na", "n/a", "n.a.", "n.a", "-", "--", "—", "included", "covered",
                "not covered", "not selected", "not applicable", "not opted", "opted", "excluded"}
_NUM_RE = re.compile(r"^[\s₹`$€£]*(?:rs\.?|inr|usd|eur|gbp|jpy)?\s*[-+]?\d[\d,]*(?:\.\d+)?\s*"
                     r"(?:%|cr\.?|crores?|lakhs?|lacs?|/-)?\s*$", re.I)
_DATE_RE = re.compile(r"^\s*\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}\s*$|^\s*\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{2,4}\s*$")


def is_value(t: str) -> bool:
    s = _ws(t).lower()
    if not s:
        return False
    return bool(_NUM_RE.match(s) or _DATE_RE.match(s) or s in _VALUE_WORDS
                or (re.search(r"\d", s) and "%" in s and len(s) < 120))


_H_SECTION = re.compile(r"^\s*(?:section|part|chapter|schedule|annexure)\s*[-–:.]?\s*(?:[ivxlc]+|\d+|[a-z])\b", re.I)
_H_MD = re.compile(r"^\s*#{1,6}\s+\S")
_H_ROMAN = re.compile(r"^\s*\(?(?:i{1,3}|iv|vi{0,3}|ix|x)\s*[).]\s*\S", re.I)
_H_NUMBER = re.compile(r"^\s*\d{1,2}\s*[.)]\s*[A-Za-z(]")
_H_LETTER = re.compile(r"^\s*\(?[a-h]\s*\)\s*\S|^\s*[a-h]\.\s+\S")


_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
_STYLE_RANK = {"section": 1, "number": 2, "letter": 3, "roman": 4}


def _ordinal(marker: str, s: str) -> Optional[int]:
    """Position a numbered heading claims in its own sequence (3 for '3.', 2 for
    'b)', 4 for 'iv)'). Used ONLY to tell a continuing sequence from a restart —
    never to decide that one heading is the parent of another."""
    s = (s or "").strip().lstrip("(")
    if marker == "number":
        m = re.match(r"(\d{1,2})\s*[.)]", s)
        return int(m.group(1)) if m else None
    if marker == "roman":
        m = re.match(r"([ivx]+)\s*[).]", s, re.I)
        return _ROMAN.get(m.group(1).lower()) if m else None
    if marker == "letter":
        m = re.match(r"([a-h])\s*[).]", s, re.I)
        return ord(m.group(1).lower()) - 96 if m else None
    return None


def heading_level(line: str) -> Optional[Tuple[int, str]]:
    """(level, marker) for a heading-shaped line; None for body text. Verbatim
    headings of ANY family — the marker is the numbering style, never a meaning."""
    s = (line or "").strip()
    if not s or len(s) > 160 or is_value(s):
        return None
    if _H_SECTION.match(s):
        return 1, "section"
    if _H_MD.match(s):
        return min(len(s) - len(s.lstrip("#")), 6), "markdown"     # explicit source level
    if _H_ROMAN.match(s):
        return 4, "roman"
    if _H_NUMBER.match(s):
        return 2, "number"
    if _H_LETTER.match(s):
        return 3, "letter"
    letters = [ch for ch in s if ch.isalpha()]
    if 3 <= len(s) <= 80 and len(letters) >= 4 and sum(ch.isupper() for ch in letters) / len(letters) > 0.85 \
            and len(s.split()) <= 10 and (s.endswith(":") or not re.search(r"\d", s)):
        return 1, "caps"
    return None


def _caps_ok(lines: List[str], i: int) -> bool:
    """An ALL-CAPS line is a heading only when it stands alone (blank line or the end
    after it, or it ends with ':'); a run of caps 'LABEL VALUE' lines is key/value text."""
    s = lines[i].strip()
    if s.endswith(":"):
        return True
    nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
    return not nxt or bool(heading_level(nxt) and heading_level(nxt)[1] != "caps")


# ═════════════════════════════════════════════════════════════════════════════
# Table grid recovery (encoding-specific) -> list of CellSpec
# ═════════════════════════════════════════════════════════════════════════════
@dataclass
class _Spec:
    row: int
    col: int
    text: str
    colspan: int = 1
    rowspan: int = 1


def _plumber_grid(inner: str) -> Tuple[Optional[List[_Spec]], int, List[str]]:
    """pdfplumber rows were written as ' | '.join(cells) joined by '\\n', and a cell's
    own line breaks survive inside it. Recover the rows: every row carries exactly
    k = n_cols - 1 separators; a zero-separator line after a complete row is a
    continuation of that row's last cell (cost 0) or the start of a new row (cost 1);
    the minimum-cost feasible segmentation wins. None when no k is feasible."""
    lines = inner.split("\n")
    seps = [len(ln.split(" | ")) - 1 for ln in lines]
    total, mx = sum(seps), max(seps) if seps else 0
    warns: List[str] = []
    if total == 0:
        return [_Spec(i, 0, ln) for i, ln in enumerate(lines) if ln.strip()], 1, warns
    cands = [k for k in range(max(mx, 1), total + 1) if total % k == 0]
    results = []
    for k in cands:
        seg = _plumber_segment(seps, k, lines)
        if seg is not None:
            results.append((k, seg))
    if not results:
        return None, 0, ["STRUCTURE_LOSS"]
    k, starts = results[0]
    if k > mx and len(starts) == 1 and len(lines) > 1:
        # "one row spanning every line, no line carrying the full width" is always
        # arithmetically feasible and almost never true: not a recoverable grid
        return None, 0, ["STRUCTURE_LOSS"]
    if k > mx:
        # no physical line carried a complete row: the column count itself is inferred
        warns.append("TABLE_ROW_AMBIGUOUS")
    specs: List[_Spec] = []
    bounds = starts + [len(lines)]
    for r in range(len(starts)):
        row_text = "\n".join(lines[bounds[r]:bounds[r + 1]])
        for c, txt in enumerate(row_text.split(" | ")):
            specs.append(_Spec(r, c, txt))
    return specs, k + 1, warns


def _plumber_segment(seps: List[int], k: int, lines: List[str]) -> Optional[List[int]]:
    """Row start line indices, each row carrying exactly k separators.

    Costs decide between equally feasible readings of a zero-separator line that
    follows a complete row: continuing a NON-empty last cell is free; continuing an
    EMPTY last cell, or starting a new row, costs 1; a new row whose first word is
    lower-case (it continues a sentence) costs 1 more."""
    n = len(seps)

    def last_empty(line: str) -> bool:
        return not line.split(" | ")[-1].strip()

    # state (c, empty_last) -> (cost, starts); empty_last only meaningful when c == k
    best: Dict[Tuple[int, bool], Tuple[int, List[int]]] = {}
    if seps[0] > k:
        return None
    best[(seps[0], seps[0] == k and last_empty(lines[0]))] = (0, [0])
    for i in range(1, n):
        s, ln, nxt = seps[i], lines[i], {}

        def put(state, cost, starts):
            if state[0] <= k and (state not in nxt or cost < nxt[state][0]):
                nxt[state] = (cost, starts)
        lower = bool(re.match(r"^\s*[a-z]", ln))
        for (c, empty), (cost, starts) in best.items():
            if c < k:
                c2 = c + s
                put((c2, c2 == k and last_empty(ln)), cost, starts)
            else:
                if s == 0:                                          # continuation of the last cell
                    put((k, empty and not ln.strip()), cost + (1 if empty else 0), starts)
                new_cost = cost + (1 if s == 0 else 0) + (1 if lower else 0)
                put((s, s == k and last_empty(ln)), new_cost, starts + [i])   # a new row
        best = nxt
        if not best:
            return None
    done = [v for (c, _), v in best.items() if c == k]
    return min(done, key=lambda v: v[0])[1] if done else None


def _markdown_grid(block: str) -> Tuple[List[_Spec], int, List[int], List[str]]:
    specs, rows, sep_seen, header_rows, warns = [], [], False, [], []
    for ln in block.split("\n"):
        s = ln.strip()
        if re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$", s):
            if rows and not sep_seen:
                header_rows = list(range(len(rows)))
            sep_seen = True
            continue
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        rows.append([c.strip() for c in s.split("|")])
    n = max((len(r) for r in rows), default=0)
    if any(len(r) != n for r in rows):
        warns.append("TABLE_RAGGED")
    for r, cells in enumerate(rows):
        for c in range(n):
            specs.append(_Spec(r, c, cells[c] if c < len(cells) else ""))
    return specs, n, header_rows, warns


class _HTMLTable(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: List[List[list]] = []
        self._cell = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            if not self.rows:
                self.rows.append([])
            self._cell = ["", int(a.get("colspan") or 1), int(a.get("rowspan") or 1), tag == "th"]
            self.rows[-1].append(self._cell)
        elif tag == "br" and self._cell is not None:
            self._cell[0] += "\n"

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell[0] += data


def _html_grid(block: str) -> Tuple[List[_Spec], int, List[int], List[str]]:
    p = _HTMLTable()
    p.feed(block)
    occupied: Dict[Tuple[int, int], bool] = {}
    specs, th_rows = [], []
    for r, row in enumerate(p.rows):
        c = 0
        if row and all(cell[3] for cell in row):
            th_rows.append(r)
        for text, cs, rs, _th in row:
            while occupied.get((r, c)):
                c += 1
            specs.append(_Spec(r, c, text.strip(), cs, rs))
            for dr in range(rs):
                for dc in range(cs):
                    occupied[(r + dr, c + dc)] = True
            c += cs
    n = max((c + 1 for (_, c) in occupied), default=0)
    return specs, n, (th_rows or None), []


# ═════════════════════════════════════════════════════════════════════════════
# Header binding (deterministic; the language model never pairs columns)
# ═════════════════════════════════════════════════════════════════════════════
def _expanded(specs: List[_Spec], n_rows: int, n_cols: int) -> List[List[str]]:
    grid = [[""] * n_cols for _ in range(n_rows)]
    for s in specs:
        for dr in range(s.rowspan):
            for dc in range(s.colspan):
                if s.row + dr < n_rows and s.col + dc < n_cols:
                    grid[s.row + dr][s.col + dc] = s.text
    return grid


def _is_colon(t: str) -> bool:
    return _ws(t) in (":", "-", "—")


def detect_rows(grid: List[List[str]], explicit_header: Optional[List[int]] = None) -> Tuple[List[int], List[int]]:
    """(caption rows, header rows) from cell SHAPES only."""
    n = len(grid)
    ncols = len(grid[0]) if grid else 0
    r, caps = 0, []
    while r < n and len(caps) < 3 and ncols > 1:
        vals = {_ws(t) for t in grid[r] if _ws(t)}
        if len(vals) == 1 and not is_value(next(iter(vals))):
            caps.append(r)
            r += 1
        else:
            break
    if explicit_header is not None:
        return caps, [h for h in explicit_header if h not in caps]
    heads = []
    while r < n and len(heads) < 3:
        row = [_ws(t) for t in grid[r]]
        filled = [t for t in row if t]
        if (not filled or any(is_value(t) for t in filled) or any(_is_colon(t) for t in row)
                or any(len(t) > 100 or re.search(r"\d{4,}", t.replace(",", "")) for t in filled)):
            break                            # a header cell is a short label, never a figure
        heads.append(r)
        r += 1
    body_left = n - (caps[-1] + 1 if caps else 0) - len(heads)
    if heads and body_left == 0 and len(heads) > 1:
        heads = []                           # an all-text table (key/value, list): no header
    return caps, heads


def _left_label(row: List[str], col: int) -> Optional[str]:
    """The label a cell is the value of. In a 'label | : | value' row the label is
    the cell before the nearest ':' on the left, and a cell that is itself followed
    by ':' is a label (no left label). Otherwise the nearest text cell on the left."""
    cells = [_ws(x) for x in row]
    if any(_is_colon(x) for x in cells):
        c = col - 1
        while c >= 0 and not cells[c]:
            c -= 1
        if c < 0 or not _is_colon(cells[c]):
            return None
        c -= 1
        while c >= 0 and not cells[c]:
            c -= 1
        return cells[c] if c >= 0 and not _is_colon(cells[c]) else None
    for c in range(col - 1, -1, -1):
        left = cells[c]
        if left and not is_value(left) and left != cells[col]:
            return left
    return None


def build_table(table_id: str, page: int, fmt: str, specs: List[_Spec], n_cols: int,
                explicit_header: Optional[List[int]] = None, caption_above: Optional[str] = None,
                heading_path: Optional[List[str]] = None, header_grid: Optional[List[List[str]]] = None,
                header_source: Optional[str] = None) -> Table:
    n_rows = max((s.row + s.rowspan for s in specs), default=0)
    grid = _expanded(specs, n_rows, n_cols)
    caps, heads = detect_rows(grid, explicit_header)
    t = Table(table_id=table_id, page=page, fmt=fmt, n_rows=n_rows, n_cols=n_cols,
              caption_rows=caps, header_rows=heads, heading_path=list(heading_path or []),
              header_source=header_source)
    cap_text = "; ".join(_ws(grid[r][0] or next((x for x in grid[r] if x), "")) for r in caps)
    cap = "; ".join(x for x in (caption_above, cap_text) if x)
    t.caption = _ws(normalize_text(cap)[0]) or None      # metadata: normalised; cells keep raw
    hgrid = header_grid if header_grid is not None else [list(grid[h]) for h in heads]
    for i in range(len(hgrid) - 1):                  # merged conceptual headers
        for c in range(1, n_cols):
            if not _ws(hgrid[i][c]) and _ws(hgrid[i][c - 1]) and _ws(hgrid[-1][c]):
                hgrid[i][c] = hgrid[i][c - 1]
    head_texts = [list(row) for row in hgrid]
    header_sig = [[_ws(x) for x in row] for row in head_texts]
    for s in specs:
        norm, _ = normalize_text(s.text)
        cell = Cell(cell_id="%s.r%d.c%d" % (table_id, s.row, s.col), page=page, table_id=table_id,
                    row=s.row, col=s.col, raw=s.text, norm=norm, colspan=s.colspan, rowspan=s.rowspan,
                    caption=t.caption, heading_path=list(t.heading_path),
                    is_caption=s.row in caps, is_header=s.row in heads)
        if not cell.is_caption and not cell.is_header:
            if [_ws(x) for x in grid[s.row]] in header_sig:
                cell.is_header = cell.repeated_header = True
            else:
                hs = []
                for row in head_texts:
                    h = _ws(row[s.col]) if s.col < len(row) else ""
                    if h and (not hs or hs[-1] != h):
                        hs.append(h)
                cell.headers = hs
                row = grid[s.row]
                first = _ws(row[0])
                if s.col > 0 and first and not is_value(first) and not _is_colon(first):
                    cell.row_label = first
                cell.left_label = _left_label(row, s.col)
        t.cells.append(cell)
    if any(c.repeated_header for c in t.cells):
        t.warnings.append("REPEATED_HEADER")
    return t


def table_lossless(source_text: str, t: Table, fmt: str) -> bool:
    """The cells account for the table's source text (whitespace-normalised)."""
    cells = _ws(" ".join(c.raw for c in sorted(t.cells, key=lambda c: (c.row, c.col))))
    if fmt == "plumber":
        src = source_text.replace(" | ", " ")
    elif fmt == "markdown":
        src = "\n".join(ln for ln in source_text.split("\n")
                        if not re.match(r"^\s*\|?\s*:?-{2,}", ln.strip())).replace("|", " ")
    else:
        src = html.unescape(re.sub(r"<[^>]+>", " ", source_text))
    return _ws(src) == cells


# ═════════════════════════════════════════════════════════════════════════════
# Page segmentation: blocks tile the raw page text
# ═════════════════════════════════════════════════════════════════════════════
_PLUMBER_RE = re.compile(r"\[TABLE\]\n?(.*?)\n?\[/TABLE\]", re.S)
_HTML_RE = re.compile(r"<table\b[^>]*>.*?</table>", re.S | re.I)
_MD_ROW = re.compile(r"^\s*\|.*\|")
_MD_SEP = re.compile(r"^\s*\|?\s*:?-{2,}")


def _table_regions(raw: str) -> List[Tuple[int, int, str, int, int]]:
    """(start, end, fmt, inner_start, inner_end) of every table region."""
    out = [(m.start(), m.end(), "plumber", m.start(1), m.end(1)) for m in _PLUMBER_RE.finditer(raw)]
    out += [(m.start(), m.end(), "html", m.start(), m.end()) for m in _HTML_RE.finditer(raw)]
    pos, run, has_sep = 0, [], False
    for ln in raw.split("\n") + [None]:
        if ln is not None and _MD_ROW.match(ln):
            run.append((pos, pos + len(ln)))
            has_sep |= bool(_MD_SEP.match(ln))
        else:
            if run and has_sep and len(run) >= 2:
                out.append((run[0][0], run[-1][1], "markdown", run[0][0], run[-1][1]))
            run, has_sep = [], False
        if ln is not None:
            pos += len(ln) + 1
    out.sort()
    kept, last = [], -1
    for reg in out:                       # nested / overlapping encodings: first wins
        if reg[0] >= last:
            kept.append(reg)
            last = reg[1]
    return kept


def _text_spans(raw: str, a: int, b: int, noise: List[Tuple[int, int, str]]):
    """Paragraph / heading / noise spans inside raw[a:b]."""
    cuts = sorted((max(a, s), min(b, e), why) for s, e, why in noise if s < b and e > a)
    pieces, pos = [], a
    for s, e, why in cuts:
        if s > pos:
            pieces.append((pos, s, None))
        if e > s:
            pieces.append((s, e, why))
        pos = max(pos, e)
    if pos < b:
        pieces.append((pos, b, None))
    out = []
    for s, e, why in pieces:
        if why:
            if raw[s:e].strip():
                out.append(("noise", s, e, why))
            continue
        para_start, para_end, lpos = None, None, s
        lines = raw[s:e].split("\n")
        for li, ln in enumerate(lines):
            ls, le = lpos, lpos + len(ln)
            lpos = le + 1
            st = ln.strip()
            if not st:
                if para_start is not None:
                    out.append(("paragraph", para_start, para_end, None))
                    para_start = None
                continue
            core_s = ls + (len(ln) - len(ln.lstrip()))
            core_e = le - (len(ln) - len(ln.rstrip()))
            hl = heading_level(st)
            if hl and (hl[1] != "caps" or _caps_ok(lines, li)):
                if para_start is not None:
                    out.append(("paragraph", para_start, para_end, None))
                    para_start = None
                out.append(("heading", core_s, core_e, None))
            else:
                if para_start is None:
                    para_start = core_s
                para_end = core_e
        if para_start is not None:
            out.append(("paragraph", para_start, para_end, None))
    return out


def page_tiles(page: Page) -> bool:
    """Blocks cover the raw page text exactly (gaps whitespace only, no overlap)."""
    pos = 0
    for b in sorted(page.blocks, key=lambda b: b.start):
        if b.start < pos or page.raw_text[pos:b.start].strip() or page.raw_text[b.start:b.end] != b.raw:
            return False
        pos = b.end
    return not page.raw_text[pos:].strip()


# ═════════════════════════════════════════════════════════════════════════════
# Document-level noise (recurring letterheads / footers / page numbers)
# ═════════════════════════════════════════════════════════════════════════════
def _digits(s: str) -> str:
    return re.sub(r"\d", "#", s)


def detect_noise(texts: List[str]) -> List[List[Tuple[int, int, str]]]:
    spans: List[List[Tuple[int, int, str]]] = [[] for _ in texts]
    live = [i for i, t in enumerate(texts) if t.strip()]
    if len(live) >= 2:
        norm = [_digits(texts[i]) for i in live]
        lcp = os.path.commonprefix(norm)
        cut = lcp.rfind(" ")
        if len(lcp) >= 25 and cut > 20:
            for i in live:
                spans[i].append((0, cut, "recurring_page_header"))
        rev = os.path.commonprefix([x[::-1] for x in norm])
        cut = rev.rfind(" ")
        if len(rev) >= 25 and cut > 20:
            for i in live:
                spans[i].append((len(texts[i]) - cut, len(texts[i]), "recurring_page_footer"))
        need = max(2, int(0.6 * len(live) + 0.999))
        seen: Dict[str, set] = {}
        for i in live:
            for ln in texts[i].split("\n"):
                k = _digits(ln.strip())
                if len(k) >= 8:
                    seen.setdefault(k, set()).add(i)
        rec = {k for k, pages in seen.items() if len(pages) >= need}
        for i in live:
            pos = 0
            for ln in texts[i].split("\n"):
                if _digits(ln.strip()) in rec:
                    st = pos + (len(ln) - len(ln.lstrip()))
                    spans[i].append((st, st + len(ln.strip()), "recurring_line"))
                pos += len(ln) + 1
    pats = [re.compile(p, re.I) for p in signals().get("noise_patterns", [])]
    for i, t in enumerate(texts):
        for p in pats:
            spans[i] += [(m.start(), m.end(), "pattern") for m in p.finditer(t)]
    for i in range(len(spans)):                       # merge overlaps
        merged = []
        for s, e, why in sorted(spans[i]):
            if merged and s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(e, merged[-1][1]), merged[-1][2])
            else:
                merged.append((s, e, why))
        spans[i] = merged
    return spans


# ═════════════════════════════════════════════════════════════════════════════
# Document parse
# ═════════════════════════════════════════════════════════════════════════════
def _source_kind(raw: str, regions, method: str) -> str:
    fmts = {r[2] for r in regions}
    if not raw.strip():
        return "empty"
    if "plumber" in fmts:
        return "digital_text_tables"
    if len(fmts) > 1:
        return "mixed"
    if "html" in fmts:
        return "ocr_html"
    if "markdown" in fmts:
        return "ocr_markdown"
    return "digital_text" if (method or "").startswith("plumber") else "flattened_text"


def _tokens(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]{2,}", s.lower())}


def _push(stack: List[Heading], h: Heading) -> List[Heading]:
    return [x for x in stack if x.level < h.level] + [h]


def parse_document(doc_id: str, pages: List[dict]) -> LayoutDocument:
    """pages: [{"page_no": int, "text": str, "method": str (optional)}] in order."""
    from backend.policy_engine.roles import classify_role
    doc = LayoutDocument(doc_id=doc_id)
    texts = [p.get("text") or "" for p in pages]
    noise = detect_noise(texts)
    stack: List[Heading] = []
    hcount = 0

    def new_heading(page_no, text, level, marker, source):
        """Place a heading. The PATH is the conservative sibling reading; how sure the
        parent is travels as parent_relation:
          confirmed  explicit source level (markdown #) or a numbering-style
                     transition (SECTION -> 1. -> a) -> i)) under the parent
          candidate  no structural evidence either way (caps captions, orphans)
          ambiguous  a numbered sequence restarts / jumps (e.g. '3.' then '2.'):
                     it may be a sibling or nested under the previous heading —
                     recorded as candidate_parent_id, never decided from the numbers."""
        nonlocal stack, hcount
        hcount += 1
        norm, _ = normalize_text(text)
        h = Heading(heading_id="h%d" % hcount, page=page_no, text=_ws(norm), raw=text, level=level,
                    marker=marker, source=source)
        prev = stack[-1] if stack and stack[-1].level == level and stack[-1].marker == marker else None
        stack = _push(stack, h)
        parent = stack[-2] if len(stack) > 1 else None
        h.parent_id = parent.heading_id if parent else None
        if parent is None:
            h.parent_relation = "confirmed" if marker in ("section", "markdown") else "candidate"
        elif marker == "markdown" and parent.marker == "markdown":
            h.parent_relation = "confirmed"
        elif marker in _STYLE_RANK and parent.marker in _STYLE_RANK and _STYLE_RANK[parent.marker] < _STYLE_RANK[marker]:
            h.parent_relation = "confirmed"
        else:
            h.parent_relation = "candidate"
        if prev is not None:
            a, b = _ordinal(marker, prev.raw), _ordinal(marker, text)
            if a is not None and b is not None and b != a + 1:
                h.parent_relation, h.candidate_parent_id = "ambiguous", prev.heading_id
            elif prev.parent_relation == "ambiguous":
                h.parent_relation, h.candidate_parent_id = "ambiguous", prev.candidate_parent_id
        h.path = [x.text for x in stack]
        doc.headings.append(h)
        return h

    for pi, pin in enumerate(pages):
        raw, pno, method = texts[pi], int(pin.get("page_no", pi + 1)), str(pin.get("method") or "")
        regions = _table_regions(raw)
        page = Page(doc_id=doc_id, page_no=pno, source_kind=_source_kind(raw, regions, method),
                    mode="empty", raw_text=raw, method=method or None)
        _, moj = normalize_text(raw)
        if moj:
            page.warnings.append("MOJIBAKE_REPAIRED")
        if noise[pi]:
            page.warnings.append("NOISE_DETECTED")
        # tile: text spans between table regions, table regions themselves
        spans, pos = [], 0
        for reg in regions:
            spans += _text_spans(raw, pos, reg[0], noise[pi])
            spans.append(("table", reg[0], reg[1], reg))
            pos = reg[1]
        spans += _text_spans(raw, pos, len(raw), noise[pi])
        bno, tno, last_text = 0, 0, None
        for kind, s, e, extra in spans:
            bno += 1
            bid = "p%d.b%d" % (pno, bno)
            braw = raw[s:e]
            norm, _ = normalize_text(braw)
            if kind == "noise":
                page.blocks.append(Block(block_id=bid, page=pno, kind="noise", start=s, end=e, raw=braw,
                                         norm=norm, noise_reason=extra))
                continue
            if kind == "heading":
                lv = heading_level(braw)
                new_heading(pno, braw, lv[0], lv[1], bid)
                page.blocks.append(Block(block_id=bid, page=pno, kind="heading", start=s, end=e, raw=braw,
                                         norm=norm, heading_path=[x.text for x in stack]))
                last_text = braw
                continue
            if kind == "paragraph":
                page.blocks.append(Block(block_id=bid, page=pno, kind="paragraph", start=s, end=e, raw=braw,
                                         norm=norm, heading_path=[x.text for x in stack]))
                last_text = braw
                continue
            _, _, fmt, ia, ib = extra
            inner = raw[ia:ib]
            tno += 1
            tid = "p%d.t%d" % (pno, tno)
            warns: List[str] = []
            explicit = None
            if fmt == "plumber":
                specs, ncols, warns = _plumber_grid(inner)
            elif fmt == "markdown":
                specs, ncols, explicit, warns = _markdown_grid(inner)
            else:
                specs, ncols, explicit, warns = _html_grid(inner)
            if specs is None or not specs:
                page.blocks.append(Block(block_id=bid, page=pno, kind="table_raw_fallback", start=s, end=e,
                                         raw=braw, norm=norm, heading_path=[x.text for x in stack]))
                page.warnings.append("STRUCTURE_LOSS")
                continue
            # a caption-row heading moves the heading path before the table is bound
            grid = _expanded(specs, max(x.row + x.rowspan for x in specs), ncols)
            caps, _ = detect_rows(grid, explicit)
            for r in caps:
                txt = next((x for x in grid[r] if _ws(x)), "")
                lv = heading_level(txt)
                if lv:
                    new_heading(pno, txt, lv[0], lv[1], "%s.r%d.c0" % (tid, r))
            above = _ws(last_text) if last_text and len(_ws(last_text)) <= 160 else None
            t = build_table(tid, pno, fmt, specs, ncols, explicit, caption_above=above,
                            heading_path=[x.text for x in stack])
            t.warnings += [w for w in warns if w not in t.warnings]
            if not table_lossless(inner, t, fmt):
                page.blocks.append(Block(block_id=bid, page=pno, kind="table_raw_fallback", start=s, end=e,
                                         raw=braw, norm=norm, heading_path=[x.text for x in stack]))
                page.warnings.append("STRUCTURE_LOSS")
                continue
            t.block_id = bid
            page.blocks.append(Block(block_id=bid, page=pno, kind="table", start=s, end=e, raw=braw,
                                     norm=norm, heading_path=list(t.heading_path), table_id=tid))
            page.table_ids.append(tid)
            doc.tables.append(t)
            last_text = None
        # duplicated representation (flowing text restating a table): related, never deleted
        for b in page.blocks:
            if b.kind != "paragraph":
                continue
            bt = _tokens(b.raw)
            for tid in page.table_ids:
                tt = _tokens(" ".join(c.raw for c in doc.table(tid).cells))
                if len(tt) >= 3 and len(tt & bt) / len(tt) >= 0.85:
                    b.duplicates.append(tid)
            if b.duplicates and "DUPLICATE_REPRESENTATION" not in page.warnings:
                page.warnings.append("DUPLICATE_REPRESENTATION")
        page.mode = ("empty" if not raw.strip() else "structured" if page.table_ids else "quotes_only")
        if page.mode == "quotes_only":
            page.warnings.append("QUOTES_ONLY")
        if page.mode == "empty":
            page.warnings.append("EMPTY_PAGE")
        page.heading_paths = [list(p) for p in dict.fromkeys(tuple(b.heading_path) for b in page.blocks if b.heading_path)]
        if not page_tiles(page):
            page.warnings.append("STRUCTURE_LOSS")
        doc.pages.append(page)
    link_across_pages(doc)
    for t in doc.tables:
        t.hints = table_hints(t)
    if any(h.parent_relation == "ambiguous" for h in doc.headings):
        doc.warnings.append("HEADING_HIERARCHY_AMBIGUOUS")
    doc.units = build_units(doc)
    doc.role = classify_role(doc)
    if doc.role.confidence < 0.5:
        doc.warnings.append("ROLE_LOW_CONFIDENCE")
    for p in doc.pages:
        for w in p.warnings:
            if w not in doc.warnings:
                doc.warnings.append(w)
    return doc


def link_across_pages(doc: LayoutDocument) -> None:
    """A table that continues on the next page: repeated header, header on page N /
    values on N+1, or a headerless continuation. Every cell keeps its own page."""
    by_page: Dict[int, List[Table]] = {}
    for t in doc.tables:
        by_page.setdefault(t.page, []).append(t)
    pages = sorted(by_page)
    for a, b in zip(pages, pages[1:]):
        if b != a + 1:
            continue
        prev, cur = by_page[a][-1], by_page[b][0]
        lone = _lone_header_row(prev, cur)
        if prev.n_cols != cur.n_cols or not (prev.header_rows or prev.header_source or lone is not None):
            continue
        base = doc.table(prev.header_source) if prev.header_source else prev
        hrows = base.header_rows or ([lone] if lone is not None and base is prev else [])
        head_grid = [[_ws(c.raw) for c in sorted((x for x in base.cells if x.row == h), key=lambda x: x.col)]
                     for h in hrows]
        cur_first = [_ws(c.raw) for c in sorted((x for x in cur.cells if x.row == min(y.row for y in cur.cells)),
                                                   key=lambda x: x.col)]
        repeated = cur_first in head_grid
        headerless = not cur.header_rows
        if not (repeated or headerless):
            continue
        rebuilt = build_table(cur.table_id, cur.page, cur.fmt,
                              [_Spec(c.row, c.col, c.raw, c.colspan, c.rowspan) for c in cur.cells], cur.n_cols,
                              explicit_header=[] if headerless else None,
                              caption_above=base.caption, heading_path=cur.heading_path or base.heading_path,
                              header_grid=[[c.raw for c in sorted((x for x in base.cells if x.row == h), key=lambda x: x.col)]
                                           for h in hrows],
                              header_source=base.table_id)
        rebuilt.block_id, rebuilt.warnings = cur.block_id, list(cur.warnings)
        if repeated:
            rebuilt.header_rows = []
            for c in rebuilt.cells:
                if c.row == min(y.row for y in rebuilt.cells):
                    c.is_header = c.repeated_header = True
                    c.headers = []
            if "REPEATED_HEADER" not in rebuilt.warnings:
                rebuilt.warnings.append("REPEATED_HEADER")
        elif lone is not None or not prev.body_rows():
            rebuilt.warnings.append("HEADER_FROM_PREVIOUS_PAGE")
        else:
            rebuilt.warnings.append("TABLE_CONTINUATION_ASSUMED")
        rebuilt.continued_from = prev.table_id
        prev.continues_to = cur.table_id
        doc.tables[doc.tables.index(cur)] = rebuilt
        by_page[b][0] = rebuilt


def _lone_header_row(prev: Table, cur: Table) -> Optional[int]:
    """A page's LAST table that is one row of labels (no digit in any cell — a header whose body starts
    overleaf) above a same-width, headerless next-page table whose first row is all figures: that row is the
    header printed on the previous page. Returns its row, else None (A79; nothing else is re-read as header)."""
    rows = {c.row for c in prev.cells}
    if prev.header_rows or prev.header_source or len(rows) != 1 or cur.header_rows or prev.n_cols != cur.n_cols:
        return None
    if not all(_ws(c.raw) for c in prev.cells) or any(re.search(r"\d", c.raw or "") for c in prev.cells):
        return None
    first = [c for c in cur.cells if c.row == min(y.row for y in cur.cells)]
    vals = [_ws(c.raw) for c in first if _ws(c.raw)]
    return rows.pop() if vals and all(re.search(r"\d", v) for v in vals) else None


def table_hints(t: Table) -> List[str]:
    """Recognition labels from reference signals over the caption + header text.
    A hint says what the table LOOKS like; it decides nothing."""
    text = " ".join([t.caption or ""] + [c.raw for c in t.cells if c.is_header or c.is_caption]
                    + [c.raw for c in t.cells if c.col == 0][:12])
    from backend.policy_engine.roles import found
    out = [k for k, rx in signals()["table_hints"].items() if found(rx, text)]
    ih = signals()["item_list_headers"]
    heads = " ".join(c.raw for c in t.cells if c.is_header)
    if found(ih["identifier"], heads) and found(ih["value"], heads) and len(t.body_rows()) >= 2:
        out.append("item_list")
    return out


def build_units(doc: LayoutDocument) -> List[StructuralUnit]:
    """Lossless partition of the non-noise blocks: every block sits in exactly one
    LEAF unit (table / text / wording_chapter / endorsement_list / preamble /
    schedule_header); SECTION units group the leaves under a top-level heading."""
    units: List[StructuralUnit] = []
    sections: Dict[str, StructuralUnit] = {}
    chain_unit: Dict[str, StructuralUnit] = {}
    cur: Optional[StructuralUnit] = None
    uno = 0

    def new(kind, path, page):
        nonlocal uno
        uno += 1
        u = StructuralUnit(unit_id="u%d" % uno, kind=kind, heading_path=list(path), pages=[page])
        units.append(u)
        top = path[0] if path else ""
        if top:
            sec = sections.get(top)
            if sec is None:
                uno += 1
                sec = StructuralUnit(unit_id="u%d" % uno, kind="section", heading_path=[top], pages=[page])
                units.append(sec)
                sections[top] = sec
            sec.children.append(u.unit_id)
            if page not in sec.pages:
                sec.pages.append(page)
        return u

    seen_heading = False
    for p in doc.pages:
        for b in p.blocks:
            if b.kind == "noise":
                continue
            if b.kind == "table":
                t = doc.table(b.table_id)
                u = chain_unit.get(t.continued_from) if t.continued_from else None
                if u is None:
                    u = new("table", t.heading_path, p.page_no)
                elif p.page_no not in u.pages:
                    u.pages.append(p.page_no)
                u.block_ids.append(b.block_id)
                u.table_ids.append(t.table_id)
                u.split_points += ["%s.r%d" % (t.table_id, r) for r in t.body_rows()]
                u.char_count += len(b.raw)
                chain_unit[t.table_id] = u
                cur = None
                continue
            seen_heading |= b.kind == "heading" and bool(b.heading_path)
            if cur is None or cur.heading_path != b.heading_path or b.kind == "heading":
                first_page = p is doc.pages[0]
                kind = "preamble" if first_page and not (seen_heading or b.heading_path) else "text"
                cur = new(kind, b.heading_path, p.page_no)
            elif p.page_no not in cur.pages:
                cur.pages.append(p.page_no)
            cur.block_ids.append(b.block_id)
            cur.split_points.append(b.block_id)
            cur.char_count += len(b.raw)
    ends = signals()["table_hints"]["endorsement_list"]
    for u in units:
        if u.kind in ("text", "preamble"):
            text = " ".join(doc.block(x).raw for x in u.block_ids)
            if re.search(ends, text, re.I):
                u.kind, u.hints = "endorsement_list", ["endorsement_list"]
            elif len(text) > 1500 and re.search(r"exclusion|condition|shall\s+not|provided\s+that", text, re.I):
                u.kind = "wording_chapter"
        if u.kind == "table":
            hs: List[str] = []
            for tid in u.table_ids:
                hs += [h for h in doc.table(tid).hints if h not in hs]
            u.hints = hs
    first = next((u for u in units if u.kind in ("preamble", "text")), None)
    if first is not None and first.kind == "preamble":
        first.kind = "schedule_header"               # relabelled by role below if not a schedule
    return units
