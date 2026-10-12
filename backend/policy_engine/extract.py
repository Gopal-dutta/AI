"""Policy Intelligence Engine — S1 / S2: the native policy read (P8).

    raw page text of ONE policy-class document
      -> P2 LayoutDocument (layout.py + roles.py: pages, tables, cells, headings, units, role)
      -> role routing (a not_policy / claim_form / unknown document is never read as a contract)
      -> bounded structural UNIT-WINDOWS rendered with cell ids
      -> ONE deep read per window (the injected `call`; the caller owns the provider)
      -> strict JSON, every unit of the window accounted for (bounded recovery by unit list)
      -> P3 grounding of every proposal (cell -> the code reads the cell; quote -> verified on
         the cited page; anchors -> the code slices the wording) — ungrounded -> QUARANTINE
      -> a PolicyModel of that document (+ the rows the report projection reads)

    build_conversion(repo, pages, loss_date)  the case's native reads merged + P4 relations /
                                              references + policy state -> adapter.Conversion
    legacy_fields(read, profile)              ONE-WAY back-compat projection (the flat policy
                                              facts + `policy_structure` current code reads)

EXTRACT EVERYTHING, CLASSIFY EVERYTHING, SELECT NOTHING FOR THE CLAIM. The reader is never
shown a claim: no loss cause, damaged item, amount, narrative, location, stage or interest
reaches `build_prompt` (it takes none), and nothing here emits an applicable / engaged /
triggered / breached / admissible result. The model is never the authority for a number: a
figure the code cannot find on the cited evidence is quarantined, never kept.

No provider, OCR, embedding or network import: `read_document` calls only the `call`
function it is given.
"""
from __future__ import annotations
from backend import strict_runtime as SR

import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from backend.policy_engine import grounding as G
from backend.policy_engine import layout as LY
from backend.policy_engine import model as M
from backend.policy_engine import numbers as N
from backend.policy_engine import ontology as O

EXTRACT_VERSION = "p8.7"                 # p8.7: A85 a labelled single-figure cell keeps its amount
PROFILE_SUFFIX = "+p8"                    # doc_repo extraction_profile marker of a v2 policy-class record
READ_OP = "policy_read"                  # the ledger operation name of a P8 call

# S0 role -> read mode. Everything else is NOT read as a contract: claim_form / not_policy (affirmative
# non-contract evidence), certificate (P2: a registration / identity certificate — Udyam, GST, incorporation —
# never the insurance contract) and unknown (no policy evidence). Such a document is claim evidence.
READ_MODES = {"schedule": "full", "endorsement": "full", "annexure": "full", "declaration": "full",
              "policy_candidate": "full", "wording": "index"}

# the bounds of the existing completion / recovery contract (doc_repo M-1): per ORIGINAL window
RECOVERY_MAX_DEPTH = 2
RECOVERY_MAX_CALLS = 7
# Structural part protection (A83) remains separate from the request bounds (A84). PART_MAX_CHARS protects STRUCTURE: a unit larger than it is split at its P2
# split points (whole blocks / whole table rows). WINDOW_CHARS bounds the INITIAL REQUEST: whole parts are
# packed, in document order, into windows under deterministic character and structural-part ceilings — a
# response-size risk control, never a relevance filter (every part is in exactly one window). Corpus evidence
# showed a row ceiling bought many extra calls while indivisible rows/parts still exceeded it. INDEX is unchanged.
# Over-bound FULL parts are recursively split on P2 block / row boundaries; an atomic oversized leaf fails closed.
PART_MAX_CHARS = 40000
WINDOW_CHARS = {"full": 12000, "index": 40000}
WINDOW_PARTS = {"full": 12, "index": 0}
WINDOW_TABLE_ROWS = {"full": 0, "index": 0}
MAX_TOKENS = {"full": 12000, "index": 9000}

# policy-core facts the reader returns (the v1 POLICY / ENDORSEMENT menu keys with a policy
# reader, plus the plan 7.1 core); the flat back-compat projection writes them under the same names
CORE_FIELDS = ("insured", "insurer", "policy_no", "base_policy_no", "endorsement_no", "endorsement_date",
               "type_of_policy", "policy_period", "extended_from", "extended_to", "risk_location", "occupancy",
               "insured_business", "interest_insured", "voyage", "territorial_limits", "project_capacity",
               "commissioning_date", "wtg_total_capacity", "wtg_total_nos", "erection_principal",
               "erection_contractor", "erection_project_name", "erection_contract_value")
# core facts that are PolicyCore attributes; the rest travel as PolicyCore.other
_CORE_ATTR = {"insured": "insured", "insurer": "insurer", "policy_no": "policy_no",
              "base_policy_no": "base_policy_no", "extended_from": "extended_from", "policy_period": "policy_period",
              "occupancy": "occupancy", "erection_project_name": "project", "type_of_policy": "type_of_policy",
              "endorsement_no": "endorsement_no", "extended_to": "extended_to",
              "interest_insured": "interest_insured", "voyage": "voyage", "territorial_limits": "territorial_limits"}

EFFECT_TYPES = ("supersedes", "modifies", "extends", "restricts", "clarifies", "references")
_STATUS_ALIASES = {"declared_zero": "zero_si", "zero": "zero_si", "not_applicable": "not_applicable_to_policy",
                   "na": "not_applicable_to_policy", "not_selected": "optional_not_selected"}
# which printed value states can evidence which insuring status (deterministic cross-check)
_STATUS_STATES = {"granted": {"figure", "yes", "covered", "included", "wording", "as_per_annexure", "as_per_reference"},
                  "not_granted": {"not_covered", "no", "nil"}, "zero_si": {"declared_zero"},
                  "optional_not_selected": {"not_selected"}, "not_applicable_to_policy": {"na"}}
# the provision list each type fills in the report projection (display glue only, never a decision)
PROVISION_LIST = {"warranty": "warranties", "exclusion": "exclusions", "addon_cover": "addon_covers",
                  "extension": "addon_covers", "condition_precedent": "conditions",
                  "condition_subsequent": "conditions", "special_condition": "conditions",
                  "notification_condition": "conditions", "claims_condition": "conditions",
                  "memorandum": "clauses", "endorsement": "clauses", "deductible_clause": "clauses",
                  "limit_clause": "clauses", "other": "clauses"}
_FIRE_TERM_KIND = {"cover_wording": "cover_wording", "insuring_clause": "cover_wording", "limit_clause": "limit",
                   "condition_precedent": "condition", "condition_subsequent": "condition",
                   "special_condition": "condition", "warranty": "warranty", "exclusion": "exclusion",
                   "memorandum": "clause", "other": "qualifier"}
_SI_CONCEPTS = ("policy_si", "si_component", "declared_value")
_DURATION = re.compile(r"\b(?:hours?|hrs?|days?|weeks?|months?|years?)\b", re.I)
_DURATION_NUM = re.compile(r"\d[\d,.]*\s*(?:hours?|hrs?|days?|weeks?|months?|years?)\b", re.I)
_ANY_NUM = re.compile(r"\d[\d,.]*")


def _is_time(pv: dict, raw: str) -> bool:
    """A printed duration is a time limit, never an amount: the reader says limit_type 'time' and the
    evidence prints a duration, or EVERY number the evidence prints is a duration ('6 months')."""
    raw = raw or ""
    if str(pv.get("limit_type") or "").strip() == "time" and _DURATION.search(raw):
        return True
    nums = _ANY_NUM.findall(raw)
    return bool(nums) and len(_DURATION_NUM.findall(raw)) == len(nums)


class ExtractError(ValueError):
    """A native read that cannot be turned into a valid model (observable, never swallowed)."""


def _ws(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


def _figure_key(figure: Any) -> Tuple[Optional[str], bool]:
    """(the number a proposed figure prints, whether it is a PERCENTAGE). A percentage ('Up to 30% of ...') is
    never a monetary amount: it is read as the printed wording / percentage it is, never as the number 30."""
    if not _ws(figure):
        return None, False
    if any(x.kind == "percentage" for x in N.scan_numbers(_ws(figure), whole=True)):
        ns = [x for x in N.scan_numbers(_ws(figure), whole=True) if x.kind == "percentage"]
        return (ns[0].normalized if len(ns) == 1 else None), True
    return G._amount_key(figure), False


def normalize_scope(v: Any, on_bad: Optional[Callable[[str], None]] = None) -> List[str]:
    """ONE scope-dimension normaliser (A77). None / '' -> []; a string -> [it, stripped] (never its characters);
    a list / tuple -> its non-blank string entries in order; a set -> sorted; anything else (a dict, a number, a
    nested list) is refused through on_bad and contributes nothing. Duplicates are kept (the caller dedupes
    by what the entry resolves to)."""
    if v is None:
        return []
    if isinstance(v, str):
        return [_ws(v)] if _ws(v) else []
    if isinstance(v, (set, frozenset)):
        v = sorted(v, key=str)
    if isinstance(v, (list, tuple)):
        out = []
        for x in v:
            if isinstance(x, str):
                if _ws(x):
                    out.append(_ws(x))
            elif x is not None and on_bad:
                on_bad(type(x).__name__ + " entry")
        return out
    if on_bad:
        on_bad(type(v).__name__)
    return []


def _nt(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _ws(s).lower().replace("&", " and ")).strip()


# ── section identity ─────────────────────────────────────────────────────────
# A printed title is NOT a section's identity: two sections of one title under different parent
# headings, for different interests or different subject matters are two sections. Identity is the
# title PLUS every structural signal both records state — the grounded heading path, the interest,
# the subject matters. A signal one side does not state (path [], interest 'other', no subject) never
# splits; a signal both state and that differs always does. Never an amount, never a claim fact.
def _path_key(path: List[str]) -> List[str]:
    return [k for k in (_nt(x) for x in path or []) if k]


def _subsequence(want: List[str], have: List[str]) -> bool:
    it = iter(have)
    return all(any(w == h for h in it) for w in want)


def _subject_keys(s: M.Section) -> Set[str]:
    return {_nt(x.value if isinstance(x, O.UnknownTerm) else x) for x in s.subject_matters or []} - {""}


def same_section(a: M.Section, b: M.Section, by_path: bool = True) -> bool:
    """Could `a` and `b` be ONE contractual section? `by_path` compares heading paths — only meaningful
    within one document (another document's headings are its own structure)."""
    if _nt(a.title) != _nt(b.title):
        return False
    if by_path and a.path and b.path and _path_key(a.path) != _path_key(b.path):
        return False
    if "other" not in (a.interest, b.interest) and a.interest != b.interest:
        return False
    sa, sb = _subject_keys(a), _subject_keys(b)
    return not (sa and sb and not sa & sb)


def _tag(doc_id: str) -> str:
    """A per-document id prefix: record ids of different documents never collide when merged."""
    return hashlib.md5(doc_id.encode("utf-8", "ignore")).hexdigest()[:6]


# ═════════════════════════════════════════════════════════════════════════════
# Routing and structural windows
# ═════════════════════════════════════════════════════════════════════════════
def source_excess_candidates(doc_id, pages):
    """doc_repo's access to the deterministic excess inventory (policy_engine.excess):
    every located excess / deductible clause of ONE document, no provider call."""
    from backend.policy_engine.excess import extract_candidates
    return extract_candidates(doc_id, pages)


def layout_for(doc_id: str, pages: List[dict]) -> LY.LayoutDocument:
    """P2 over the page text the pipeline already holds ({page_no, text, method?})."""
    return LY.parse_document(doc_id, [{"page_no": int(p.get("page_no")), "text": p.get("text") or "",
                                        "method": p.get("method") or ""} for p in pages])


def route(layout: LY.LayoutDocument) -> Dict[str, Any]:
    """{read, role, subrole, mode, reason}. The S0 role routes the read; the model never promotes a
    document to a policy role (a not_policy / claim_form / unknown document is claim-side or unproven)."""
    role = layout.role.role if layout.role else "unknown"
    sub = layout.role.subrole if layout.role else None
    mode = READ_MODES.get(role)
    return {"read": mode is not None, "role": role, "subrole": sub, "mode": mode or "",
            "reason": ("S0 role %s" % role) if mode else
                      ("S0 role %s — not read as a contract (no policy evidence, or affirmative non-policy "
                       "evidence)" % role)}


class _Part:
    """One window-able piece of a structural unit: a unit, or a slice of an oversize unit."""

    def __init__(self, pid: str, unit: LY.StructuralUnit, block_ids: List[str], rows: Optional[Dict[str, List[int]]]):
        self.pid, self.unit, self.block_ids, self.rows = pid, unit, block_ids, rows
        self.text = ""
        self.table_rows = 0
        self.oversized_atomic = False


def _heading_level(layout: LY.LayoutDocument, block_id: str) -> int:
    h = next((x for x in layout.headings if x.source == block_id), None)
    return max(1, min(3, h.level)) if h else 1


def render_table(t: LY.Table, rows: Optional[List[int]] = None) -> str:
    """[TABLE p3.t2 | caption: ... | path: ...] header + rows as [c<k> <header>=<text>]; cell ids
    are addressed <table id>.r<row>.c<col> (plan 9 S0 render)."""
    head = "[TABLE %s%s%s]" % (t.table_id, (" | caption: %s" % _ws(t.caption)) if t.caption else "",
                               (" | path: %s" % " > ".join(t.heading_path)) if t.heading_path else "")
    out = [head]
    hdr = [c for c in t.cells if c.is_header and not c.repeated_header]
    if hdr:
        out.append("  header: " + " | ".join(_ws(c.raw) for c in sorted(hdr, key=lambda c: (c.row, c.col))))
    want = set(rows) if rows is not None else set(t.body_rows())
    for r in sorted(want):
        cells = sorted((c for c in t.cells if c.row == r), key=lambda c: c.col)
        if not cells:
            continue
        out.append("  r%d: %s" % (r, " ".join("[c%d %s=%s]" % (c.col, " / ".join(_ws(h) for h in c.headers) or "-",
                                                               _ws(c.raw)) for c in cells)))
    out.append("[/TABLE]")
    return "\n".join(out)


def _render_blocks(layout: LY.LayoutDocument, block_ids: List[str], rows: Optional[Dict[str, List[int]]]) -> str:
    out: List[str] = []
    page = None
    for bid in block_ids:
        b = layout.block(bid)
        if b is None or b.kind == "noise":
            continue
        if b.page != page:
            page = b.page
            out.append("[p%d]" % page)
        if b.kind == "heading":
            out.append("[H%d] %s" % (_heading_level(layout, bid), _ws(b.raw)))
        elif b.kind == "table" and b.table_id and layout.table(b.table_id):
            out.append(render_table(layout.table(b.table_id), (rows or {}).get(b.table_id)))
        elif b.kind == "table_raw_fallback":
            out.append("[RAW TABLE TEXT — quote only]\n%s\n[/RAW]" % b.raw.strip())
        else:
            out.append(b.raw.strip())
    return "\n".join(x for x in out if x)


def parts_for(layout: LY.LayoutDocument, max_chars: int = PART_MAX_CHARS) -> List[_Part]:
    """Every LEAF unit as one part; a unit larger than a window is split at its P2 split points
    (whole blocks, whole table rows) into u<k>#1, u<k>#2 ... — never inside a block or a row. A unit
    that renders nothing (only recurring letterhead / footer noise) has nothing to read and is no part."""
    out: List[_Part] = []
    for u in layout.units:
        if u.kind == "section":
            continue
        p = _Part(u.unit_id, u, list(u.block_ids), None)
        p.text = _render_blocks(layout, p.block_ids, None)
        p.table_rows = sum(len(t.body_rows()) for t in layout.tables
                           if t.table_id in {getattr(layout.block(bid), "table_id", None)
                                             for bid in p.block_ids})
        if not p.text.strip():
            continue
        if len(p.text) <= max_chars:
            out.append(p)
            continue
        pieces: List[Tuple[str, Optional[Tuple[str, List[int]]]]] = []
        for bid in u.block_ids:
            b = layout.block(bid)
            t = layout.table(b.table_id) if b is not None and b.kind == "table" and b.table_id else None
            if t is None:
                pieces.append((bid, None))
            else:
                body = t.body_rows()
                step = max(1, len(body) * max_chars // max(1, len(render_table(t))))
                for i in range(0, len(body), step):
                    pieces.append((bid, (t.table_id, body[i:i + step])))
        k, cur, cur_rows, size = 0, [], {}, 0
        for bid, tr in pieces:
            txt = _render_blocks(layout, [bid], {tr[0]: tr[1]} if tr else None)
            if cur and size + len(txt) > max_chars:
                k += 1
                q = _Part("%s#%d" % (u.unit_id, k), u, cur, cur_rows or None)
                q.text = _render_blocks(layout, cur, cur_rows or None)
                q.table_rows = sum(len(rows) for rows in cur_rows.values())
                out.append(q)
                cur, cur_rows, size = [], {}, 0
            if bid not in cur:
                cur.append(bid)
            if tr:
                cur_rows.setdefault(tr[0], []).extend(tr[1])
            size += len(txt)
        if cur:
            k += 1
            q = _Part("%s#%d" % (u.unit_id, k), u, cur, cur_rows or None)
            q.text = _render_blocks(layout, cur, cur_rows or None)
            q.table_rows = sum(len(rows) for rows in cur_rows.values())
            out.append(q)
    return out


def split_part(layout: LY.LayoutDocument, part: _Part) -> List[_Part]:
    """DECOMPOSITION of ONE part whose reply could not be completed: its whole blocks halved, or a lone
    table block halved by rows — never inside a block or a row. [] when the part is one block that cannot
    be halved (one paragraph, one table row): that part is then named incomplete, never re-sent as is."""
    bids = list(part.block_ids)
    if len(bids) > 1:
        h = len(bids) // 2
        groups = [(bids[:h], None), (bids[h:], None)]
        if part.rows:
            tid = {b: getattr(layout.block(b), "table_id", None) for b in bids}
            groups = [(g, {t: r for t, r in part.rows.items() if any(tid[b] == t for b in g)} or None)
                      for g, _r in groups]
    else:
        b = layout.block(bids[0]) if bids else None
        t = layout.table(b.table_id) if b is not None and b.kind == "table" and b.table_id else None
        rows = (part.rows or {}).get(t.table_id) if t is not None and part.rows else (t.body_rows() if t else [])
        if t is None or len(rows or []) < 2:
            return []
        h = len(rows) // 2
        groups = [(bids, {t.table_id: rows[:h]}), (bids, {t.table_id: rows[h:]})]
    out = []
    for k, (g, r) in enumerate(groups, 1):
        q = _Part("%s/%d" % (part.pid, k), part.unit, list(g), r)
        q.text = _render_blocks(layout, q.block_ids, r)
        q.table_rows = sum(len(rows) for rows in (r or {}).values())
        if q.text.strip():
            out.append(q)
    return out if len(out) > 1 else []


def _part_rows(part: _Part) -> int:
    return part.table_rows


def requestable_parts(layout: LY.LayoutDocument, parts: List[_Part], max_chars: int) -> Tuple[List[_Part], List[dict]]:
    """Recursively decompose over-risk parts only at whole-block / whole-row boundaries.

    Returned child ids preserve ancestry (uN/1/2), and table renderings retain the table's
    id, caption, headers and heading path. An indivisible oversized leaf is returned with an
    explicit diagnostic; callers must fail closed before making any provider call.
    """
    ready: List[_Part] = []
    oversized: List[dict] = []

    def visit(part: _Part) -> None:
        if len(part.text) <= max_chars:
            ready.append(part)
            return
        children = split_part(layout, part)
        if not children:
            part.oversized_atomic = True
            ready.append(part)
            oversized.append({"code": "OVERSIZED_ATOMIC_UNIT", "part_id": part.pid, "chars": len(part.text),
                              "unit_id": part.unit.unit_id,
                              "pages": list(part.unit.pages), "kind": part.unit.kind})
            return
        for child in children:
            visit(child)

    for part in parts:
        visit(part)
    return ready, oversized


def windows_for(parts: List[_Part], max_chars: int = WINDOW_CHARS["full"],
                max_parts: int = WINDOW_PARTS["full"],
                max_table_rows: int = WINDOW_TABLE_ROWS["full"]) -> List[List[_Part]]:
    """Pack whole requestable parts in order under response-risk bounds.

    FULL callers must run requestable_parts first so a part above max_chars is decomposed
    at P2 boundaries or rejected as an oversized atomic unit.
    """
    wins: List[List[_Part]] = []
    cur: List[_Part] = []
    size = 0
    for p in parts:
        rows = sum(_part_rows(x) for x in cur)
        if cur and (size + len(p.text) > max_chars
                    or (max_parts and len(cur) >= max_parts)
                    or (max_table_rows and rows + _part_rows(p) > max_table_rows)):
            wins.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += len(p.text)
    if cur:
        wins.append(cur)
    return wins


# ═════════════════════════════════════════════════════════════════════════════
# The prompt (plan 11.2, finalised) — policy text ONLY
# ═════════════════════════════════════════════════════════════════════════════
def _vocab(key: str) -> str:
    return " | ".join(O.values(key))


def _fill(text: str, **kw: str) -> str:
    for k, v in kw.items():
        text = text.replace("{%s}" % k, v)
    return text


READ_RULES = _fill("""POLICY READ — structure, meaning and evidence (Policy Intelligence Engine S1 / S2)

You read ONE insurance document the way an experienced insurance surveyor reads a policy. You
EXTRACT and CLASSIFY. You never judge whether anything applies to a claim: no claim is shown to
you, on purpose, and none exists for you.

INPUT FORMAT: [pN] starts page N. [H1]/[H2]/[H3] are printed headings. A table is
[TABLE <table id> | caption: ... | path: ...] with rows "r<k>: [c<j> <column header>=<cell text>]";
the cell id is <table id>.r<k>.c<j> (e.g. p3.t2.r4.c3). [RAW TABLE TEXT] is a table whose grid
could not be recovered: cite it by quote only. The text is split into UNITS (=== UNIT <id> ===).

OUTPUT: STRICT JSON, one object, no commentary, no code fence, ONLY these keys (an empty list may
be left out; any other key makes the whole reply unusable):
{"units_completed": [<every unit id you read to the end>],
 "units_without_provisions": [<wording index only: a completed unit that prints no provision>],
 "document_role": {"role": "...", "subrole": "", "page": 1, "quote": "..."},
 "program": {"family": "...", "title": "<printed title verbatim>", "page": 1, "quote": "..."},
 "core": [{"field": "...", "value": "...", "page": 1, "quote": "..."}],
 "sections": [{"key": "S1", "title": "<verbatim>", "family": "...", "interest": "...",
               "subject_matters": [], "insuring_status": "...", "status_evidence": {"cell": "", "page": 0, "quote": ""},
               "coverage_basis": [], "path": []}],
 "values": [{"label": "<printed row label>", "section": "<section key>", "path": [], "sl_no": "",
             "cell": "<cell id>" , "page": 0, "quote": "", "figure": "<the figure as printed, or empty>",
             "value_concept": "...", "currency": "<ISO code only if the evidence prints a currency>",
             "coverage_basis": "", "valuation_basis": "", "aggregation_basis": "", "limit_type": "",
             "total_scope": "", "subject_matter": "", "property_category": "", "item": "", "level": 1,
             "scopes": {}, "reference": ""}],
 "provisions": [{"type": "...", "title": "<printed title>", "code": "", "section": "", "path": [], "page": 0,
                 "anchor_start": "<first 8-12 words verbatim>", "anchor_end": "<last 8-12 words verbatim>",
                 "wording_status": "present|referenced", "quote": "", "limit": null, "scopes": {}}],
 "subjects": [{"section": "", "subject_matter": "", "property_category": "", "description": "", "page": 0,
               "identifiers": {"schedule_item_no": "", "serial_number": "", "asset_id": "", "machine_no": "",
                               "wtg_id": "", "make": "", "model": "", "capacity": "", "location": ""},
               "value": null}],
 "locations": [{"id": "L1", "kind": "...", "address": "<verbatim>", "parent": "", "page": 0}],
 "co_insurance": [{"insurer": "<verbatim>", "share": "<as printed>", "role": "leader|follower|", "page": 0,
                   "cell": "", "quote": ""}],
 "effects": [{"type": "...", "target": "<what it changes, verbatim>", "original": null, "revised": null,
              "effective_from": "", "effective_to": "", "scope": "<section / interest it names, verbatim>",
              "policy_no": "", "wording": {"page": 0, "quote": "<the modifying words verbatim>"}}],
 "references": [{"text": "<verbatim, e.g. as per Memo 6>", "target_type": "...", "page": 0, "quote": ""}]}
("limit", "value", "original", "revised" are value objects shaped like an entry of "values".)

RULES
1. EVIDENCE FOR EVERY VALUE. A table value cites its "cell"; the code reads the figure from that
   cell. A running-text value gives its "page" and the SHORTEST verbatim "quote" containing its
   label and figure. "figure" is only a copy of what the evidence prints — never type a figure
   that is not inside the cited cell or quote. Anything you cannot cite, leave out.
2. VALUE_CONCEPT BEFORE VALUE. For every printed amount or indicator answer "what does this
   represent economically and contractually?" and choose ONE value_concept. Decide from the row
   label, column header, caption, section heading, parent row and surrounding wording — NEVER from
   the size of the number, its position, it being the latest figure, or two figures being equal
   or adding up. Unsure -> "unknown". value_concept: {value_concept}.
   policy_si = the insured value of a subject matter / interest as the policy declares it;
   si_component = a printed part of a sum insured; declared_value = a value the insured declares;
   sublimit = a narrower cap in a circumstance; addon_limit = an extension / add-on / expense
   allowance; liability_limit = a third-party liability limit; deductible = an excess / deductible
   / franchise; premium_tax = premium, tax, duty, instalment, brokerage; cover_indicator = YES /
   NO / Included / a cover marker; invoice_value / replacement_value / market_value / claim_value /
   assessed_value = such an amount printed in the document (never a policy value).
3. EXTRACT EVERY meaningful printed value — every row of every table, every limit, excess,
   premium line and indicator, not only likely sums insured. PRESERVE EMPTY / 0 / 0.00 / NIL /
   NA / "—" / NOT COVERED / NOT SELECTED / "As per Annexure" exactly as printed (cite the cell).
4. PROGRAM != SECTION. "program.family" and every section "family" is one of the listed families
   when the document prints that family, else the printed name VERBATIM (an unfamiliar family is
   never forced into a known one). program families: {program_family}. section families:
   {section_family}. interest: {section_interest}. subject matters: {subject_matter}.
5. A PRINTED HEADING IS NOT COVER. insuring_status ({insuring_status}) needs "status_evidence":
   the cell / quote that states it (a figure, YES / NO, NIL, 0, Not Covered, Not Selected, Not
   Applicable, cover wording). No such evidence -> "unknown".
6. HIERARCHY: "path" = the printed headings / parent rows above the item; "level" 1 = item,
   2 = sub-item, 3 = component; "total_scope" (section | table | row) only where the row is
   printed as a total.
7. BASES only when printed: coverage_basis ({coverage_basis}); valuation_basis ({valuation_basis});
   aggregation_basis ({aggregation_basis}). limit_type: {limit_type}.
8. CURRENCY: the ISO code of a currency the evidence prints (₹ / Rs. / INR -> INR, USD, EUR ...);
   nothing printed -> "". Never convert.
9. SCOPES only when the wording STATES them: section_scope, interest_scope, property_scope,
   item_scope, location_scope, peril_scope, stage_scope, time_scope, territorial_scope,
   transit_scope, expense_scope. Never from what a policy family usually covers.
10. PROVISIONS: index EVERY provision the text prints. type: {provision_type}. "title" and
   "code" as printed. Present wording: "anchor_start" = its first 8-12 words and "anchor_end" =
   its last 8-12 words, VERBATIM (the code slices the wording between them; a one-line provision
   repeats the line as anchor_start and leaves anchor_end empty). A provision named here whose
   wording is NOT printed here: "wording_status": "referenced" with the naming text as "quote"
   — never paraphrase or supply its wording.
11. REFERENCES: "as per Memo 6", "as per Annexure", "refer clause X" — recorded verbatim with
   target_type ({reference_target_type}); never interpreted, never filled in.
12. SUBJECTS: every individually scheduled item with every printed identifier. Never merge items
   because their values match.
13. EFFECTS (endorsement / extension / declaration): each change — type ({effect_types}), the
   target, the original value if printed, the revised value, effective from / to, the section /
   interest it names, the policy number printed, and the modifying words verbatim. Record what
   the wording says; never assume it replaces anything.
14. CO-INSURANCE: insurer and share as printed; leader / follower only where printed. A share
   never reduces a sum insured.
15. document_role: {document_role}; subrole: {document_subrole}.
16. core "field" is one of: {core_fields}. Values verbatim; insured / insurer as "NAME\\nADDRESS".
17. NO RELEVANCE, NO APPLICABILITY, NO CLAIM REASONING. Never say what applies, is engaged,
   triggered, breached, admissible or operative.
18. ONLY THE TEXT OF THIS REQUEST: cite only its cells, pages and wording; the other parts of the
   document are read separately and merged. A unit you did not read to the end is left out of
   "units_completed" (it is read again) — never listed to look complete.
""", value_concept=_vocab("value_concept"), program_family=_vocab("program_family"),
           section_family=_vocab("section_family"), section_interest=_vocab("section_interest"),
           subject_matter=_vocab("subject_matter"), insuring_status=_vocab("insuring_status"),
           coverage_basis=_vocab("coverage_basis"), valuation_basis=_vocab("valuation_basis"),
           aggregation_basis=_vocab("aggregation_basis"), limit_type=_vocab("limit_type"),
           provision_type=_vocab("provision_type"), reference_target_type=_vocab("reference_target_type"),
           effect_types=" | ".join(EFFECT_TYPES), document_role=_vocab("document_role"),
           document_subrole=_vocab("document_subrole"), core_fields=" | ".join(CORE_FIELDS))

SYSTEM = "You are a meticulous insurance policy reader. Output STRICT JSON only."

_MODE_NOTE = {
    "full": "Read everything: program, core, sections, EVERY value, EVERY provision, subjects, locations, "
            "co-insurance, effects, references.",
    "index": "WORDING BOOKLET — STRUCTURAL INDEX: return EVERY provision (type, title, code, section, page, "
             "anchors) exhaustively — none is left out because it looks unimportant — plus sections, references and "
             "any value the wording prints. A completed unit that prints no provision at all is listed in "
             "\"units_without_provisions\"; any other completed unit must yield its provisions.",
}


def build_prompt(role: str, subrole: Optional[str], mode: str, parts: List[_Part]) -> str:
    """The per-window request: THIS document's own rendered units and its S0 role — nothing else. It has
    no claim argument and carries not even the uploaded file name (a name can say anything), so no claim
    fact can reach it."""
    pages = sorted({pg for p in parts for pg in p.unit.pages})
    span = ("page %d" % pages[0]) if len(pages) == 1 else ("pages %d-%d" % (pages[0], pages[-1])) if pages else "?"
    head = ("DOCUMENT — S0 role: %s%s — %s. %s\nUNITS in this request (list each in \"units_completed\" "
            "only when you have read it to the end): %s\n" % (role, ("/" + subrole) if subrole else "", span,
                                                              _MODE_NOTE[mode], ", ".join(p.pid for p in parts)))
    body = "\n\n".join("=== UNIT %s (%s, %s) ===\n%s" % (p.pid, p.unit.kind,
                                                         "pages " + ",".join(str(x) for x in p.unit.pages), p.text)
                       for p in parts)
    return head + "\n" + body


# ═════════════════════════════════════════════════════════════════════════════
# The strict JSON contract
# ═════════════════════════════════════════════════════════════════════════════
_LISTS = ("core", "sections", "values", "provisions", "subjects", "locations", "co_insurance", "effects", "references")
_TOP_KEYS = set(_LISTS) | {"units_completed", "units_without_provisions", "document_role", "program"}


def parse_reply(text: str) -> Tuple[Optional[dict], str]:
    """(object, "") or (None, why). Strict: ONE JSON object in the contract shape — 'units_completed' a
    list of unit ids, every record key a list, 'document_role' / 'program' objects, and NO other key (a
    reply that files its records under a key the contract does not have would otherwise read as a complete
    read that found nothing). One surrounding code fence is tolerated; nothing else is salvaged."""
    t = (text or "").strip()
    if not t:
        return None, "empty reply"
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.S)
    if m:
        t = m.group(1)
    try:
        obj = json.loads(t)
    except ValueError as e:
        return None, "malformed JSON (%s)" % e
    if not isinstance(obj, dict):
        return None, "the reply is not a JSON object"
    extra = sorted(set(obj) - _TOP_KEYS)
    if extra:
        return None, "unknown top-level key(s) %s — not the contract shape" % extra
    uc = obj.get("units_completed")
    if not isinstance(uc, list) or not all(isinstance(u, str) for u in uc):
        return None, "units_completed missing (or not a list of unit ids)"
    for k in _LISTS + ("units_without_provisions",):
        if obj.get(k) is not None and not isinstance(obj[k], list):
            return None, "%s is not a list" % k
    for k in ("document_role", "program"):
        if obj.get(k) is not None and not isinstance(obj[k], dict):
            return None, "%s is not an object" % k
    return obj, ""


# ═════════════════════════════════════════════════════════════════════════════
# Text location (exact, then representation-only) — the code, never the model, reads the page
# ═════════════════════════════════════════════════════════════════════════════
def _norm_with_map(raw: str) -> Tuple[str, List[int], List[int]]:
    t, st, en = G.norm_map(raw)
    return t.lower(), st, en


def find_spans(raw: str, quote: str) -> List[Tuple[int, int, str]]:
    """Every (start, end, status) where `quote` is printed in `raw`: exact slices are 'verified';
    only when there is none, representation-only matches (whitespace, case, mojibake, ligatures,
    OCR 0/O 1/l in digit runs) are 'fuzzy'. The span is always an exact slice of `raw`."""
    q = quote or ""
    if not q.strip():
        return []
    out, i = [], raw.find(q)
    while i >= 0:
        out.append((i, i + len(q), "verified"))
        i = raw.find(q, i + 1)
    if out:
        return out
    nq = _norm_with_map(q)[0].strip()
    if len(nq) < 3:
        return []
    nt, st, en = _norm_with_map(raw)
    j = nt.find(nq)
    while j >= 0:
        out.append((st[j], en[j + len(nq) - 1], "fuzzy"))
        j = nt.find(nq, j + 1)
    return out


def _lines_printed(text: str, page_compact: str) -> bool:
    lines = [G.compact(x) for x in str(text).split("\n") if G.compact(x)]
    return bool(lines) and all(x in page_compact for x in lines)


# ═════════════════════════════════════════════════════════════════════════════
# Grounding one document's proposals
# ═════════════════════════════════════════════════════════════════════════════
class DocumentRead:
    """The native read of one document: its PolicyModel plus what the projection and the case merge need."""

    def __init__(self, doc_id: str, rt: Dict[str, Any]):
        self.doc_id, self.route = doc_id, rt
        self.policy: Optional[M.PolicyModel] = None
        self.rows: Dict[str, dict] = {}
        self.effects: List[dict] = []
        self.notes: List[str] = []
        self.incomplete_units: List[str] = []
        self.units: List[str] = []
        self.calls = 0
        self.stats: Dict[str, Any] = {}

    def to_dict(self) -> dict:
        return {"version": EXTRACT_VERSION, "doc": self.doc_id, "route": self.route,
                "policy": self.policy.to_dict() if self.policy is not None else None, "rows": self.rows,
                "effects": self.effects, "notes": self.notes, "incomplete_units": self.incomplete_units,
                "units": self.units, "calls": self.calls, "stats": self.stats}

    @classmethod
    def from_dict(cls, d: dict) -> "DocumentRead":
        r = cls(d["doc"], d.get("route") or {})
        r.policy = M.PolicyModel.from_dict(d["policy"]) if d.get("policy") else None
        r.rows, r.effects, r.notes = dict(d.get("rows") or {}), list(d.get("effects") or []), list(d.get("notes") or [])
        r.incomplete_units, r.units = list(d.get("incomplete_units") or []), list(d.get("units") or [])
        r.calls, r.stats = int(d.get("calls") or 0), dict(d.get("stats") or {})
        return r


class _Grounder:
    """Turns reply objects into grounded model records for ONE document. Deterministic; the model's text
    is only ever COMPARED with the page — what survives is what the page prints.

    UNIT ADMISSION (the completion contract, per unit): a record is admitted only from a reply whose
    request carried its evidence AND that listed the unit holding that evidence in 'units_completed'. A
    record from a unit the reply did not complete is left out (the unit is read again, or named
    incomplete — a half-read unit is never half-kept); a record citing evidence outside its request is
    quarantined (the reader can only cite the text it was given)."""

    def __init__(self, layout: LY.LayoutDocument, rt: Dict[str, Any], parts: Optional[List[_Part]] = None):
        self.lay, self.rt = layout, rt
        self.ix = G._index(layout)
        self.source = G.ROLE_SOURCE.get(rt["role"], "unknown")
        self.tag = _tag(layout.doc_id)
        self.n: Dict[str, int] = {}
        self.sections: Dict[str, M.Section] = {}
        self.values: List[M.Value] = []
        self.provisions: List[M.Provision] = []
        self.subjects: List[M.SubjectItem] = []
        self.locations: List[M.Location] = []
        self.references: List[M.Reference] = []
        self.shares: List[M.CoInsuranceShare] = []
        self.core: Dict[str, M.Fact] = {}
        self.quarantine: List[M.QuarantineEntry] = []
        self.rows: Dict[str, dict] = {}
        self.effects: List[dict] = []
        self.notes: List[str] = []
        self.program: Optional[Tuple[Any, Optional[M.Origin]]] = None
        self.seen: Set[Any] = set()
        self.by_ev: Dict[Any, M.Value] = {}                 # one printed element -> its one value
        self.qseen: Set[str] = set()
        self.spans: List[Tuple[int, int, str]] = []         # present provisions: global [start, end), id
        self.ref_at: Dict[Any, M.Reference] = {}          # (page, offset) of a printed reference -> its record
        self.grounding: Dict[str, int] = {}
        self.admission = {"uncompleted": 0, "outside": 0}
        self.page_raw = {p.page_no: p.raw_text for p in layout.pages}
        self.page_blocks = {p.page_no: p.blocks for p in layout.pages}
        self.order = [p.page_no for p in layout.pages]
        self.goff: Dict[int, int] = {}                      # page -> global offset (pages joined by one newline)
        _o = 0
        for p in layout.pages:
            self.goff[p.page_no] = _o
            _o += len(p.raw_text) + 1
        self.block_parts: Dict[str, List[_Part]] = {}
        for p in parts or []:
            for bid in p.block_ids:
                self.block_parts.setdefault(bid, []).append(p)
        self.window: Set[str] = set()                       # this reply's request (unit ids)
        self.done: Set[str] = set()                         # the units this reply completed
        self.keys: Dict[str, str] = {}                      # this reply's own section keys -> section ids
        self.sec_at: Dict[Tuple[int, int], str] = {}        # a section title's grounded print -> its section

    # ── bookkeeping ──────────────────────────────────────────────────────────
    def _id(self, k: str) -> str:
        self.n[k] = self.n.get(k, 0) + 1
        return "%s%s.%d" % (k, self.tag, self.n[k])

    def note(self, code: str, text: str) -> None:
        line = "%s: %s — %s" % (code, self.lay.doc_id, _ws(text).replace(";", ","))
        if line not in self.notes:
            self.notes.append(line)

    def _count(self, status: str) -> None:
        self.grounding[status] = self.grounding.get(status, 0) + 1

    def quarantine_it(self, kind: str, rec: Any, code: str, why: str, page: Any = None, proposed: Any = None) -> None:
        """Kept (never dropped), never selectable; one entry per distinct proposal and reason. Only a value,
        provision or item can become a Builder candidate row; a core fact, section, location, share, effect or
        reference that failed grounding is counted and noted, never a candidate row."""
        r = rec if isinstance(rec, dict) else {"value": rec}
        sig = json.dumps([kind, code, r], sort_keys=True, default=str)
        if sig in self.qseen:
            return
        self.qseen.add(sig)
        lst = {"value": _row_list(r.get("value_concept") or ""), "provision": PROVISION_LIST.get(r.get("type"), "clauses"),
               "subject": "insured_items", "subject_identifier": "insured_items"}.get(kind, "")
        row = {"description": _ws(r.get("label") or r.get("title") or r.get("field") or r.get("insurer") or
                                  r.get("address") or r.get("text") or r.get("description") or ""),
               "name": _ws(r.get("title") or r.get("label") or ""), "amount": _ws(r.get("figure") or ""),
               "code": _ws(r.get("code") or "")}
        self.quarantine.append(M.QuarantineEntry(
            record={"kind": kind, "list": lst, "source_file": self.lay.doc_id, "row": row, "proposal": r},
            why=why, reason_code=code, proposed=proposed,
            evidence=M.Evidence(document_id=self.lay.doc_id, page=page) if isinstance(page, int) else None))
        self._count("ungrounded")

    def origin(self, page: Optional[int], status: str, cell: Optional[str] = None, quote: Optional[str] = None) -> M.Origin:
        return M.Origin(source_type=self.source, document_id=self.lay.doc_id, document_role=self.rt["role"],
                        page=page, cell=cell, quote=quote, grounding=status)

    def classified(self, what: str) -> M.DerivationInfo:
        return M.DerivationInfo(method="llm_classification", inputs=["p8:%s:%s" % (self.lay.doc_id, what)],
                                confidence="medium", notes=["classified by the P8 policy read"])

    @staticmethod
    def _page(p: Any) -> Optional[int]:
        try:
            return int(p)
        except (TypeError, ValueError):
            return None

    # ── unit admission ───────────────────────────────────────────────────────
    def pids_at(self, page: Optional[int], pos: Optional[int]) -> Set[str]:
        """The unit(s) whose rendered block holds offset `pos` of `page` (none for letterhead noise, which
        is never rendered to the reader)."""
        for b in self.page_blocks.get(page, []):
            if pos is not None and b.start <= pos < b.end:
                return set() if b.kind == "noise" else {p.pid for p in self.block_parts.get(b.block_id, [])}
        return set()

    def pids_of_cell(self, cell: LY.Cell) -> Set[str]:
        t = self.lay.table(cell.table_id)
        ps = self.block_parts.get(t.block_id, []) if t is not None else []
        own = {p.pid for p in ps if not p.rows or cell.row in (p.rows.get(cell.table_id) or [])}
        return own or {p.pid for p in ps}

    def _rank(self, pids: Set[str]) -> int:
        return 0 if pids & self.done else 1 if pids & self.window else 2

    def gate(self, pids: Set[str], kind: str, rec: Any, page: Any, code: str, what: str, level: str = "done") -> bool:
        """Admission of one grounded record: 'done' — its evidence lies in a unit this reply COMPLETED;
        'window' — in this reply's request (a section heading / the printed title only)."""
        if pids & (self.done if level == "done" else self.window):
            return True
        if pids & self.window:
            self.admission["uncompleted"] += 1          # read again or named incomplete — never half-kept
            return False
        self.admission["outside"] += 1
        self.quarantine_it(kind, rec, code, "%s: the cited evidence is outside the text of this request" % what,
                           page if isinstance(page, int) else None)
        return False

    # ── locating text ────────────────────────────────────────────────────────
    def locate(self, quote: Any, page: Optional[int]) -> Tuple[Optional[str], Optional[int], Optional[str], str, Set[str], Optional[int]]:
        """(status, page, exact raw slice, error code, unit ids, start offset). The quote must be printed on
        the cited page (or on the page whose PRINTED number is the cited one; with no page cited, on exactly
        one page) — elsewhere -> GROUNDING_PAGE_MISMATCH. Of several prints on that page, one inside a unit
        this reply completed is preferred."""
        q = str(quote or "").strip()
        if not _ws(q):
            return None, None, None, "UNGROUNDED_VALUE", set(), None
        hits = {n: find_spans(self.page_raw[n], q) for n in self.order}
        hits = {n: h for n, h in hits.items() if h}
        if not hits:
            return None, None, None, "UNGROUNDED_VALUE", set(), None
        if page in hits:
            n = page
        else:
            rec = [x for x in hits if self.ix.printed.get(x) == page] if page is not None else list(hits)
            if len(rec) != 1:
                return None, None, None, "GROUNDING_PAGE_MISMATCH", set(), None
            n = rec[0]
        best = min(((self._rank(self.pids_at(n, a)), a, b, st) for a, b, st in hits[n]), key=lambda x: (x[0], x[1]))
        _r, a, b, st = best
        return st, n, self.page_raw[n][a:b], "", self.pids_at(n, a), a

    def _find_page(self, text: str) -> Optional[int]:
        """The page printing `text` (no page cited): one whose print lies in this reply's request first."""
        q = str(text or "").strip()
        found = [(min(self._rank(self.pids_at(n, a)) for a, _b, _s in h), i, n)
                 for i, n in enumerate(self.order) for h in [find_spans(self.page_raw[n], q)] if h]
        return min(found)[2] if found else None

    # ── sections ─────────────────────────────────────────────────────────────
    def section_keys(self, obj: dict, window: Set[str], done: Set[str]) -> Dict[str, str]:
        """This reply's section keys -> section ids. A key is the reply's own label, never shared with
        another reply (two windows may both say 'S1'); the printed title is a section's identity."""
        self.window, self.done = set(window), set(done)
        keys: Dict[str, str] = {}
        for s in obj.get("sections") or []:
            if isinstance(s, dict):
                sid = self.add_section(s)
                if sid and _nt(s.get("key")):
                    keys[_nt(s.get("key"))] = sid
        return keys

    def section_id(self, key: Any) -> Optional[str]:
        """A record's section: this reply's own key, else a section of that printed title. Never invented."""
        k = _nt(key)
        if not k:
            return None
        if k in self.keys:
            return self.keys[k]
        same = [s for s, y in self.sections.items() if _nt(y.title) == k]
        if len(same) == 1:
            return same[0]
        self.note("SECTION_UNRESOLVED", "a record names section %r, which %s — kept without a section"
                  % (_ws(key)[:60], "several sections of that printed title carry (never a pick)" if same else
                     "neither this reply nor a printed title carries"))
        return None

    def path_at(self, page: Optional[int], pos: Optional[int], title: str) -> List[str]:
        """The P2 heading path ABOVE a section title printed at `pos` of `page` (the title's own heading —
        its heading block, or the caption heading of the table printing it — is not its own parent)."""
        for b in self.page_blocks.get(page, []):
            if pos is not None and b.start <= pos < b.end:
                path = list(b.heading_path)
                if path and (b.kind == "heading" or _nt(path[-1]) == _nt(title) or (
                        b.table_id and _nt(title) in _nt(path[-1]) and any(
                            h.text == path[-1] and h.source.startswith(b.table_id + ".") for h in self.lay.headings))):
                    path = path[:-1]
                return [re.sub(r"^#+\s*", "", _ws(x)) for x in path]
        return []

    def locate_section(self, title: str, page: Optional[int], want: List[str]):
        """locate() for a section title + the grounded P2 path of the print. When the title is printed more
        than once on that page, the print whose P2 path carries the reader's proposed parents is the one
        meant (the proposal SELECTS among printed positions; it is never stored as a fact)."""
        st, pg, raw, code, pids, a = self.locate(title, page)
        if st is None:
            return st, pg, raw, code, pids, a, []
        path = self.path_at(pg, a, title)
        if want and not _subsequence(want, _path_key(path)):
            alts = [(self._rank(self.pids_at(pg, x)), x, y, z) for x, y, z in find_spans(self.page_raw[pg], title)
                    if _subsequence(want, _path_key(self.path_at(pg, x, title)))]
            if alts:
                _r, a, b, st = min(alts, key=lambda t: (t[0], t[1]))
                raw, pids, path = self.page_raw[pg][a:b], self.pids_at(pg, a), self.path_at(pg, a, title)
        return st, pg, raw, code, pids, a, path

    def add_section(self, s: dict) -> Optional[str]:
        """One section proposal -> a section id. IDENTITY (same_section): the printed title AND the grounded
        heading path AND the interest AND the subject matters — the same print, or a compatible reprint (a
        continuation page, another window, a repeated table header) is the SAME section; the same title
        under another parent / for another interest or subject is ANOTHER section; a proposal two existing
        sections could both be is kept apart (SECTION_IDENTITY_AMBIGUOUS). The stored path is P2's, never
        the reader's (a proposed path P2 does not carry is SECTION_PATH_UNGROUNDED)."""
        title = _ws(s.get("title"))
        if not title:
            return None
        interest = s.get("interest") if s.get("interest") in O.values("section_interest") else "other"
        subjects = [O.term("subject_matter", _ws(x)) for x in s.get("subject_matters") or [] if _ws(x)]
        want = _path_key(s.get("path") if isinstance(s.get("path"), list) else [])
        if want and want[-1] == _nt(title):
            want = want[:-1]
        st, pg, raw, code, pids, a, path = self.locate_section(
            title, self._page(s.get("page")) or self._find_page(title), want)
        probe = M.Section(sid="", title=_ws(raw) if st else title, family=O.UnknownTerm("unknown"), interest=interest,
                          insuring_status="unknown", heading_present=True, subject_matters=subjects, path=path)
        if st is None:
            # an ungroundable re-mention of a section already read: that section, when only ONE can be meant
            same = [sid for sid, x in self.sections.items() if same_section(x, probe, by_path=False)]
            if len(same) == 1:
                self._status(self.sections[same[0]], s)
                return same[0]
            self.quarantine_it("section", s, code, "section title %r is not printed in %s" % (title[:80], self.lay.doc_id),
                               self._page(s.get("page")))
            return None
        claimed = self.sec_at.get((pg, a))
        if claimed is not None and not same_section(self.sections[claimed], probe):
            # that print is already another section: the proposal means another print of the title, if any
            alts = [(self._rank(self.pids_at(pg, x)), x, y, z) for x, y, z in find_spans(self.page_raw[pg], title)
                    if (pg, x) not in self.sec_at
                    and (not want or _subsequence(want, _path_key(self.path_at(pg, x, title))))]
            if alts:
                _r, a, b, st = min(alts, key=lambda t: (t[0], t[1]))
                raw, pids, path = self.page_raw[pg][a:b], self.pids_at(pg, a), self.path_at(pg, a, title)
                probe.path = path
        if want and not _subsequence(want, _path_key(path)):
            self.note("SECTION_PATH_UNGROUNDED", "section '%s': the proposed parent headings %s are not the printed "
                      "structure above it — its path is the printed one %s" % (_ws(raw), s.get("path"), path))
        sid = self.sec_at.get((pg, a))
        if sid is None:
            same = [x for x, y in self.sections.items() if same_section(y, probe)]
            if len(same) == 1:
                sid = same[0]
            elif same:
                self.note("SECTION_IDENTITY_AMBIGUOUS", "section '%s' (path %s) could be any of %s — kept apart, "
                          "never merged by its title" % (_ws(raw), path, ", ".join(same)))
        if sid is not None:
            self.sec_at[(pg, a)] = sid
            self._status(self.sections[sid], s)
            return sid
        if not self.gate(pids, "section", s, pg, "GROUNDING_PAGE_MISMATCH", "section %r" % title[:60], level="window"):
            return None
        sid = self._id("S")
        fam = _ws(s.get("family")) or title
        sec = M.Section(sid=sid, title=_ws(raw), family=O.term("section_family", fam), interest=interest,
                        insuring_status="unknown", heading_present=True, subject_matters=subjects, path=path)
        sec.coverage_basis = [O.term("coverage_basis", _ws(x)) for x in s.get("coverage_basis") or []
                              if _ws(x) and self.basis_printed(x)]
        self.sections[sid] = sec
        self.sec_at[(pg, a)] = sid
        self._status(sec, s)
        self._count(st)
        self.rows[sid] = {"list": "section", "source_file": self.lay.doc_id,
                          "row": {"description": sec.title, "level": 0, "section": sec.title}}
        return sid

    def _status(self, sec: M.Section, s: dict) -> None:
        status = _STATUS_ALIASES.get(_ws(s.get("insuring_status")).lower(), _ws(s.get("insuring_status")).lower())
        if not status or status == "unknown" or sec.insuring_status != "unknown":
            return
        ok, origin, why = self.status_evidence(status, s.get("status_evidence") or {}, sec.title)
        if ok:
            sec.insuring_status, sec.status_origin = status, origin
        else:
            self.note("INSURING_STATUS_UNEVIDENCED", "section '%s' proposed %s: %s — kept unknown" % (sec.title, status, why))

    def status_evidence(self, status: str, ev: dict, title: str) -> Tuple[bool, Optional[M.Origin], str]:
        """A status needs its OWN printed evidence, read in a unit this reply completed: a cell / quote that is
        more than the heading and whose printed state can mean that status ('granted' never rests on 'Not
        Covered')."""
        if status not in O.values("insuring_status"):
            return False, None, "not an insuring status"
        cell = self.ix.cells.get(_ws((ev or {}).get("cell")))
        if cell is not None:
            text, origin, pids = cell.raw, self.origin(cell.page, "verified", cell=cell.cell_id), self.pids_of_cell(cell)
        else:
            st, pg, raw, code, pids, _a = self.locate(_ws((ev or {}).get("quote")), self._page((ev or {}).get("page")))
            if st is None:
                return False, None, "its evidence is not printed (%s)" % code
            text, origin = raw, self.origin(pg, st, quote=raw)
        if not pids & self.done:
            return False, None, "its evidence lies outside the units this reply completed"
        rest = G.compact(text).replace(G.compact(title), "")
        if not rest.strip():
            return False, None, "the only evidence is the heading itself"
        state = N.parse_value(text)[0]
        if state not in _STATUS_STATES.get(status, set()):
            return False, None, "the evidence prints %s" % state
        return True, origin, ""

    def basis_printed(self, basis: Any) -> bool:
        """A basis is kept only where its words are printed in the document."""
        words = [w for w in _nt(basis).split() if len(w) >= 4]
        return bool(words) and any(w in _nt(" ".join(self.page_raw.values())) for w in words)

    # ── values ───────────────────────────────────────────────────────────────
    def value(self, pv: dict, default_concept: str = "unknown", sid_hint: Optional[str] = None) -> Optional[M.Value]:
        if not isinstance(pv, dict):
            return None
        concept = pv.get("value_concept") or default_concept
        if concept not in O.values("value_concept"):
            self.note("VALUE_CONCEPT_UNKNOWN", "'%s' proposed the unlisted concept %r — kept as unknown"
                      % (_ws(pv.get("label"))[:60], concept))
            concept = "unknown"
        label = _ws(pv.get("label"))
        sid = sid_hint or self.section_id(pv.get("section"))
        page = self._page(pv.get("page"))
        cell_id = _ws(pv.get("cell"))
        figure = _ws(pv.get("figure"))
        if concept in O.values("policy_side_concepts") and self.source not in O.values("policy_sources"):
            self.quarantine_it("value", pv, "POLICY_SOURCE_UNCONFIRMED" if self.source == "unknown" else
                               "CLAIM_VALUE_NOT_POLICY", "%s proposed from %s (S0 role %s)"
                               % (concept, self.lay.doc_id, self.rt["role"]), page, figure)
            return None
        if cell_id:
            res = self._cell_value(pv, cell_id, page, figure, concept, label, sid)
        elif _ws(pv.get("quote")):
            res = self._quote_value(pv, page, figure, concept, label, sid)
        else:
            self.quarantine_it("value", pv, "UNGROUNDED_VALUE", "no cell and no quote cited — nothing to verify", page, figure)
            return None
        if res is None:
            return None
        v, key = res
        prev = self.by_ev.get(key)
        if prev is not None:
            # ONE printed element is ONE value. Read twice with two meanings, its meaning is not established
            if prev.value_concept != v.value_concept and prev.value_concept != "unknown":
                self.note("VALUE_CONCEPT_DISAGREEMENT", "'%s' (%s) was read as %s and as %s — kept as unknown"
                          % (prev.label[:60], prev.raw or "", prev.value_concept, v.value_concept))
                prev.value_concept = "unknown"
                self.rows[prev.vid]["list"] = _row_list("unknown")
                self.rows[prev.vid]["row"]["value_kind"] = _value_kind("unknown")
            return prev
        self.by_ev[key] = v
        self._attributes(v, pv)
        self.values.append(v)
        self.rows[v.vid] = {"list": _row_list(v.value_concept), "source_file": self.lay.doc_id,
                            "row": {"sl_no": self._printed_or_blank(pv.get("sl_no"), v.origin.page),
                                    "description": v.label, "amount": v.raw or "",
                                    "level": _level(pv.get("level")), "section": self.sections[sid].title if sid else "",
                                    "value_kind": _value_kind(v.value_concept), "source_pages": str(v.origin.page or "")}}
        ref = _ws(pv.get("reference"))
        if ref:
            self.reference({"text": ref, "page": v.origin.page, "quote": ref,
                            "target_type": pv.get("reference_type")}, from_=v.vid)
        return v

    def _printed_or_blank(self, s: Any, page: Optional[int]) -> str:
        s = _ws(s)
        return s if s and page in self.page_raw and G.compact(s) in self.ix.page_compact.get(page, "") else ""

    def _time_value(self, label: str, raw: str, concept: str, sid, origin: M.Origin, what: str) -> M.Value:
        self._count(origin.grounding or "verified")
        return M.Value(vid=self._id("v"), label=label, raw=_ws(raw), amount=None, value_state="wording",
                       limit_type="time", currency=M.Currency.unknown(), value_concept=concept, sid=sid,
                       origin=origin, derivation=self.classified(what))

    def _cell_value(self, pv, cell_id, page, figure, concept, label, sid) -> Optional[Tuple[M.Value, Any]]:
        cell = self.ix.cells.get(cell_id)
        if cell is None:
            self.quarantine_it("value", pv, "GROUNDING_CELL_MISMATCH", "cited cell %s does not exist" % cell_id, page, figure)
            return None
        if page is not None and page != cell.page and self.ix.printed.get(cell.page) != page:
            self.quarantine_it("value", pv, "GROUNDING_PAGE_MISMATCH", "cited page %s, cell %s is on page %s"
                               % (page, cell_id, cell.page), page, figure)
            return None
        if not self.gate(self.pids_of_cell(cell), "value", pv, cell.page, "GROUNDING_CELL_MISMATCH", "cell %s" % cell_id):
            return None
        key = ("cell", cell_id)
        own = label or _ws(cell.row_label) or _ws(cell.left_label) or cell_id
        if _is_time(pv, cell.raw):
            # a printed duration (indemnity period, time excess) is a time limit, never an amount
            return self._time_value(own, cell.raw, concept, sid, self.origin(cell.page, "verified", cell=cell_id),
                                    cell_id), key
        state, nums, _ref = N.parse_value(cell.raw)
        figs = [x for x in nums if x.kind in ("amount", "number") and x.normalized is not None]
        pct = [x for x in nums if x.kind == "percentage"]
        fk, fpct = _figure_key(figure)
        # A85: a cell printing its label AND exactly one figure ('Limit : By Rail/ Road : <figure>') carries that
        # amount as surely as a figure-only cell — the reader proposed it and the cell prints it once, no
        # percentage beside it. It is grounded the same way; its concept (a limit stays a limit) is unchanged.
        plain = state in ("figure", "declared_zero") and len(figs) == 1
        labelled_figure = (not plain and bool(fk) and not fpct and not pct and len(figs) == 1
                           and figs[0].normalized == fk)
        res = None
        if plain or labelled_figure:
            want = figure or cell.raw
            res = G.ground_proposal({"document_id": self.lay.doc_id, "page": cell.page, "cell_id": cell_id,
                                     "amount": want, "label": label or None,
                                     "value_concept": concept, "source_type": self.source}, {self.lay.doc_id: self.lay})
            if labelled_figure and not self._amount_kept(res):
                res = None                   # not grounded as an amount: the cell's printed wording, as before A85
        if res is not None:
            if not self._amount_kept(res):
                q = res.quarantine
                self.quarantine_it("value", pv, (q.reason_code if q else None) or "UNGROUNDED_VALUE",
                                   (q.why if q else "not grounded"), page, figure)
                return None
            g = res.grounding
            self._count(g.status)
            return M.Value(vid=self._id("v"), label=own, raw=_ws(cell.raw), amount=float(res.matched.normalized),
                           value_state=state if state in ("figure", "declared_zero") else "figure",
                           limit_type="monetary", currency=self._evidence_currency(res, pv, own),
                           value_concept=self._kept_concept(res, concept, own), sid=sid,
                           origin=self.origin(g.page, g.status, cell=cell_id, quote=g.raw_quote),
                           derivation=self.classified(cell_id)), key
        # not ONE plain figure: the cell's own printed text is the value; a model figure it does not print fails
        if fk and fk not in {x.normalized for x in (pct if fpct else figs)}:
            self.quarantine_it("value", pv, "NUMERIC_CONFLICT", "cell %s prints %r, not %r" % (cell_id, _ws(cell.raw), figure),
                               page, figure)
            return None
        ctx = " ".join(list(cell.headers) + [cell.row_label or "", cell.left_label or "", cell.caption or ""])
        # a printed state is not an amount: a cover indicator ('YES' under a 'Sum Insured' column) is never
        # contradicted by the amount signals of its column (P3's disagreement check is about what an AMOUNT is)
        bad, sig = G.concept_disagrees(concept, ctx) if concept != "cover_indicator" else (False, set())
        if bad:
            self.quarantine_it("value", pv, "VALUE_CONCEPT_DISAGREEMENT", "proposed %s, the printed context reads as %s"
                               % (concept, sorted(sig)), page, figure)
            return None
        if label and not G._tokens(label) <= G._tokens(ctx + " " + cell.raw):
            self.quarantine_it("value", pv, "GROUNDING_LABEL_MISMATCH", "label %r is not the printed label of %s"
                               % (label, cell_id), page, figure)
            return None
        self._count("verified")
        return M.Value(vid=self._id("v"), label=own, raw=_ws(cell.raw) or None, amount=None, value_state=state,
                       limit_type=_limit_type(pv, pct, figs, state), currency=self._currency_in(cell.page, cell.raw, cell_id),
                       percentage=float(pct[0].normalized) if len(pct) == 1 and pct[0].normalized else None,
                       value_concept=concept, sid=sid, origin=self.origin(cell.page, "verified", cell=cell_id),
                       derivation=self.classified(cell_id)), key

    def _quote_value(self, pv, page, figure, concept, label, sid) -> Optional[Tuple[M.Value, Any]]:
        st, pg, raw, code, pids, a = self.locate(pv.get("quote"), page)
        if st is None:
            self.quarantine_it("value", pv, code, "the quote is %s" % ("printed on another page than cited"
                               if code == "GROUNDING_PAGE_MISMATCH" else "not printed in %s" % self.lay.doc_id), page, figure)
            return None
        if not self.gate(pids, "value", pv, pg, "GROUNDING_PAGE_MISMATCH", "quote"):
            return None
        span_key = ("span", pg, a, a + len(raw))
        if _is_time(pv, raw):
            return self._time_value(label or _ws(raw)[:120], raw, concept, sid, self.origin(pg, st, quote=raw),
                                    "p%s" % pg), span_key
        state = N.parse_value(raw)[0]
        # a number inside a reference ('Memo 6', 'clause 4') or a date is not a figure of this value
        skip = [(r.start, r.end) for r in N.scan_references(raw)] + [(d.start, d.end) for d in N.scan_dates(raw)]
        scan = N.scan_numbers(G.ocr_digits(raw), whole=len(raw.split()) == 1, exclude=skip)
        amounts = [x for x in scan if x.kind in ("amount", "number") and x.normalized is not None]
        pct = [x for x in N.scan_numbers(raw, exclude=skip) if x.kind == "percentage"]
        fk, fpct = _figure_key(figure)
        want = (None if fpct else fk) if figure else (amounts[0].normalized if len(amounts) == 1 and not pct else None)
        if figure and want is None and not fpct:
            self.quarantine_it("value", pv, "NUMBER_PARSE_AMBIGUOUS", "the proposed figure %r is not a readable number"
                               % figure, page, figure)
            return None
        if want is not None:
            prop = {"document_id": self.lay.doc_id, "page": pg, "quote": raw, "amount": want, "label": label or None,
                    "value_concept": concept, "source_type": self.source}
            res = G.ground_proposal(prop, {self.lay.doc_id: self.lay})
            twin = self._table_twin(res.found_at, raw) if "GROUNDING_CELL_MISMATCH" in res.reason_codes else None
            if twin is not None:
                # the quote sits in flowing text that RESTATES a table (P2 duplicate representation) and the figure's
                # only other print is one cell of that table: the table is authoritative for values (plan S0, as P7)
                res = G.ground_proposal(dict(prop, quote=None, cell_id=twin.cell_id, page=twin.page),
                                        {self.lay.doc_id: self.lay})
            if not self._amount_kept(res):
                q = res.quarantine
                self.quarantine_it("value", pv, (q.reason_code if q else None) or "UNGROUNDED_VALUE",
                                   (q.why if q else "not grounded"), page, figure)
                return None
            g = res.grounding
            # the reader's quote matched only after a representation change: FUZZY, whatever the re-grounding of
            # the page's own slice says (plan S3 step 2)
            status = "fuzzy" if st == "fuzzy" and g.status == "verified" else g.status
            self._count(status)
            key = ("cell", g.cell_id) if g.cell_id else ("fact", g.block_id, g.raw_start, g.raw_end)
            return M.Value(vid=self._id("v"), label=label or _ws(raw)[:120], raw=_ws(raw),
                           amount=float(res.matched.normalized), value_state="figure", limit_type="monetary",
                           currency=self._evidence_currency(res, pv, label or _ws(raw)[:120]),
                           value_concept=self._kept_concept(res, concept, label or _ws(raw)[:120]), sid=sid, origin=self.origin(g.page, status, cell=g.cell_id, quote=raw),
                           derivation=self.classified("p%s" % pg)), key
        # wording / percentage / formula / state: the verbatim printed quote IS the value; never computed
        bad, sig = G.concept_disagrees(concept, raw)
        if bad:
            self.quarantine_it("value", pv, "VALUE_CONCEPT_DISAGREEMENT", "proposed %s, the quote reads as %s"
                               % (concept, sorted(sig)), page, figure)
            return None
        self._count(st)
        return M.Value(vid=self._id("v"), label=label or _ws(raw)[:120], raw=_ws(raw), amount=None,
                       value_state=state if state != "figure" else "wording",
                       limit_type=_limit_type(pv, pct, amounts, state), currency=self._currency_in(pg, raw, None),
                       percentage=float(pct[0].normalized) if len(pct) == 1 and pct[0].normalized else None,
                       value_concept=concept, sid=sid, origin=self.origin(pg, st, quote=raw),
                       derivation=self.classified("p%s" % pg)), span_key

    def _table_twin(self, found_at: List[str], quote: str = "") -> Optional[LY.Cell]:
        """The ONE table cell a quoted figure belongs to when every flowing-text print of it is a block P2
        relates as a duplicate representation of that cell's table: the only cell printing the figure, or —
        several cells printing the same figure — the only one whose OWN text the quote restates (the quote
        inside the cell, or the cell inside the quote). Else None (really ambiguous)."""
        cells = [x for x in found_at or [] if x in self.ix.cells]
        blocks = [self.lay.block(x) for x in found_at or [] if x not in self.ix.cells]
        if len(cells) > 1 and quote:
            cq = G.compact(quote)
            cells = [x for x in cells if G.compact(self.ix.cells[x].raw) and
                     (cq in G.compact(self.ix.cells[x].raw) or G.compact(self.ix.cells[x].raw) in cq)]
        if len(cells) != 1 or not blocks:
            return None
        cell = self.ix.cells[cells[0]]
        ok = all(b is not None and b.kind == "paragraph" and cell.table_id in b.duplicates for b in blocks)
        return cell if ok else None

    # an uncertain ATTRIBUTE of a grounded amount (its currency, its meaning) never removes the amount (A76)
    _ATTRIBUTE_ONLY = frozenset({"CURRENCY_CONFLICT", "VALUE_CONCEPT_DISAGREEMENT"})

    def _amount_kept(self, res) -> bool:
        """Selectable, or refused ONLY for an attribute of a figure whose number, location and label are
        grounded: the evidence's currency is in conflict (the amount is kept, currency unknown) or the printed
        context reads as another concept than proposed (kept, concept unknown — never the proposed meaning)."""
        return res.selectable or (res.status in ("verified", "fuzzy") and res.matched is not None
                                  and bool(res.reason_codes) and set(res.reason_codes) <= self._ATTRIBUTE_ONLY)

    def _kept_concept(self, res, concept: str, label: str) -> str:
        if "VALUE_CONCEPT_DISAGREEMENT" not in res.reason_codes:
            return concept
        self.note("VALUE_CONCEPT_DISAGREEMENT", "'%s': proposed %s, its printed context reads otherwise — kept with "
                  "concept unknown" % (label[:60], concept))
        return "unknown"

    def _evidence_currency(self, res, pv: dict, label: str) -> M.Currency:
        """The currency the EVIDENCE states (P3: the figure's own marker or its bound header / label / caption),
        else unknown — never the reader's proposal, never a default (A76). A proposal the evidence does not
        state is named CURRENCY_UNGROUNDED; the value itself survives."""
        conflict = "CURRENCY_CONFLICT" in res.reason_codes
        cur = res.currency if res.currency is not None and not conflict else M.Currency.unknown()
        pc = _ws(pv.get("currency")).upper()
        if conflict:
            self.note("CURRENCY_CONFLICT", "'%s': its printed context states more than one currency — kept with "
                      "currency unknown" % label[:60])
        if pc and pc != (cur.code or ""):
            self.note("CURRENCY_UNGROUNDED", "'%s': proposed currency %s is not stated by its evidence (%s) — kept "
                      "with the evidence's currency" % (label[:60], pc, cur.code or "unknown"))
        return cur

    def _currency_in(self, page: int, text: str, cell_id: Optional[str]) -> M.Currency:
        """The currency the printed figures INSIDE this evidence carry, when exactly one explicit code."""
        q = G.compact(text)
        facts = [f for f in self.ix.fs.facts if f.grounding.page == page and not f.quarantined
                 and ((cell_id and f.grounding.cell_id == cell_id) or
                      (not cell_id and G.compact(f.grounding.raw_quote or "") and G.compact(f.grounding.raw_quote or "") in q))]
        codes = {f.currency.code for f in facts if f.currency is not None and f.currency.status == "explicit"}
        if len(codes) == 1:
            src = next(f for f in facts if f.currency is not None and f.currency.status == "explicit")
            return M.Currency.from_dict(src.currency.to_dict())
        return M.Currency.unknown()

    def _attributes(self, v: M.Value, pv: dict) -> None:
        ctx = self._context(v)
        for attr, key in (("coverage_basis", "coverage_basis"), ("valuation_basis", "valuation_basis"),
                          ("aggregation_basis", "aggregation_basis")):
            x = _ws(pv.get(attr))
            if x and self._stated(x, ctx):
                setattr(v, attr, O.term(key, x))
            elif x:
                self.note("BASIS_UNSUPPORTED", "%s %r of '%s' is not printed with it — dropped" % (attr, x, v.label[:60]))
        for attr, key in (("subject_matter", "subject_matter"), ("property_category", "property_category")):
            x = _ws(pv.get(attr))
            if x:
                setattr(v, attr, O.term(key, x))
        ts = _ws(pv.get("total_scope"))
        if ts in O.values("total_scope"):
            v.total_scope = ts
        if _ws(pv.get("item")):
            v.item_id = _ws(pv.get("item"))
        v.scopes = self.scopes(pv.get("scopes"), ctx, "'%s'" % v.label[:60])

    def _context(self, v: M.Value) -> str:
        parts = [v.label, v.raw or "", v.origin.quote or ""]
        if v.origin.cell and v.origin.cell in self.ix.cells:
            c = self.ix.cells[v.origin.cell]
            parts += list(c.headers) + [c.caption or "", c.row_label or "", c.left_label or ""] + list(c.heading_path)
        if v.sid:
            parts.append(self.sections[v.sid].title)
        return " ".join(parts)

    @staticmethod
    def _stated(term: Any, ctx: str) -> bool:
        """A domain term is 'stated' when one of its own words (>= 4 letters) is printed in the evidence."""
        words = [w for w in _nt(term).split() if len(w) >= 4]
        c = _nt(ctx)
        return any(w in c or (len(w) > 5 and w[:5] in c) for w in words)

    def _scope_list(self, sc: dict, dim: str, what: str) -> List[str]:
        """normalize_scope (A77): a scope dimension as the list of its stated entries. A scalar string is ONE
        entry — never iterated into characters; a list / tuple keeps its order; a set is sorted (stable); None /
        blank -> []. Any other shape (a dict, a number) is not a stated scope: dropped and named."""
        return normalize_scope(sc.get(dim), lambda bad: self.note(
            "SCOPE_UNSUPPORTED", "%s %s has the shape %s, not a list of stated entries — dropped" % (what, dim, bad)))

    def scopes(self, sc: Any, ctx: str, what: str) -> Optional[M.Scopes]:
        """Only STATED scopes: a peril / stage / expense / property term survives only when its own words
        are printed in the record's evidence — never from what a family usually covers."""
        if not isinstance(sc, dict) or not sc:
            return None
        out = M.Scopes()
        for dim in ("peril_scope", "stage_scope", "expense_scope", "property_scope"):
            key = {"peril_scope": "normalized_peril", "stage_scope": "risk_stage", "expense_scope": "expense_head",
                   "property_scope": "subject_matter"}[dim]
            for x in self._scope_list(sc, dim, what):
                if not _ws(x):
                    continue
                if self._stated(x, ctx):
                    getattr(out, dim).append(O.term(key, _ws(x)))
                else:
                    self.note("SCOPE_UNSUPPORTED", "%s %s %r is not stated in its evidence — dropped" % (what, dim, x))
        for x in self._scope_list(sc, "interest_scope", what):
            if x in O.values("section_interest"):
                out.interest_scope.append(x)
        for dim in ("item_scope", "location_scope", "time_scope", "territorial_scope", "transit_scope"):
            for x in self._scope_list(sc, dim, what):
                if _ws(x) and G.compact(x) in G.compact(ctx):
                    getattr(out, dim).append(_ws(x))
                elif _ws(x):
                    self.note("SCOPE_UNSUPPORTED", "%s %s %r is not printed in its evidence — dropped" % (what, dim, x))
        for x in self._scope_list(sc, "section_scope", what):
            same = [s for s, y in self.sections.items() if _nt(y.title) == _nt(x)]
            sid = self.keys.get(_nt(x)) or (same[0] if len(same) == 1 else None)
            if sid:
                out.section_scope.append(sid)
            elif same:
                self.note("SCOPE_UNSUPPORTED", "%s section_scope %r names %d sections of that printed title — "
                          "dropped, never a pick" % (what, x, len(same)))
        return out if out.to_dict() else None

    # ── provisions ───────────────────────────────────────────────────────────
    def provision(self, pp: dict) -> Optional[M.Provision]:
        if not isinstance(pp, dict):
            return None
        ptype = pp.get("type") if pp.get("type") in O.values("provision_type") else "other"
        title = _ws(pp.get("title"))
        code = _ws(pp.get("code"))
        page = self._page(pp.get("page"))
        sid = self.section_id(pp.get("section"))
        if _ws(pp.get("wording_status")).lower().startswith("ref"):
            st, pg, raw, err, pids, a = self.locate(_ws(pp.get("quote")) or title, page)
            if st is None:
                self.quarantine_it("provision", pp, err, "the naming text of referenced provision %r is not printed"
                                   % title, page)
                return None
            if not self.gate(pids, "provision", pp, pg, "GROUNDING_PAGE_MISMATCH", "provision %r" % title[:60]):
                return None
            key = ("prov", pg, a, ptype)
            if key in self.seen:
                return None
            self.seen.add(key)
            self._count(st)
            pr = M.Provision(pid=self._id("x"), title=title if G.compact(title) in G.compact(raw) else _ws(raw)[:200],
                             provision_type=ptype, wording_status="referenced_unavailable",
                             origin=self.origin(pg, st, quote=raw), code=code if code and G.compact(code) in G.compact(raw)
                             else None, sid=sid)
            self._add_provision(pr, pp)
            self.reference({"text": _ws(raw), "page": pg, "quote": raw,
                            "target_type": "memo" if re.search(r"\bmemo", raw, re.I) else "clause"}, from_=pr.pid)
            return pr
        a0, a1 = _ws(pp.get("anchor_start")), _ws(pp.get("anchor_end"))
        span = self.anchored(a0, a1, page)
        if span is None:
            self.quarantine_it("provision", pp, "ANCHOR_UNGROUNDED", "the anchors of %r do not locate ONE printed "
                               "provision in %s" % (title or a0[:60], self.lay.doc_id), page)
            return None
        pg, wording, st, a = span
        if not self.gate(self.pids_at(pg, a), "provision", pp, pg, "GROUNDING_PAGE_MISMATCH", "provision %r"
                         % (title or a0)[:60]):
            return None
        key = ("prov", pg, a, ptype)
        if key in self.seen:
            return None
        self.seen.add(key)
        self._count(st)
        t = title if title and G.compact(title) in G.compact(self.page_raw.get(pg, "")) else _ws(a0)[:200]
        g0 = self.goff[pg] + a
        pr = M.Provision(pid=self._id("x"), title=t, provision_type=ptype, wording_status="present",
                         origin=self.origin(pg, st, quote=a0), code=code if code and G.compact(code) in
                         G.compact(self.page_raw.get(pg, "")) else None, sid=sid, wording=wording,
                         anchor_start=a0, anchor_end=a1 or None)
        self.spans.append((g0, g0 + len(wording), pr.pid))
        pr.scopes = self.scopes(pp.get("scopes"), wording + " " + t, "provision '%s'" % t[:60])
        self._add_provision(pr, pp)
        return pr

    def _add_provision(self, pr: M.Provision, pp: dict) -> None:
        self.provisions.append(pr)
        self.rows[pr.pid] = {"list": PROVISION_LIST.get(pr.provision_type, "wording"), "source_file": self.lay.doc_id,
                             "row": {"name": pr.title, "code": pr.code or "", "section": self.sections[pr.sid].title
                                     if pr.sid else "", "source_pages": str(pr.origin.page or "")}}
        lim = pp.get("limit")
        if isinstance(lim, dict):
            v = self.value(lim, "addon_limit" if pr.provision_type in ("addon_cover", "extension") else "sublimit",
                           sid_hint=pr.sid)
            if v is not None:
                pr.limit_vid = v.vid
                self.rows[pr.pid]["row"]["limit"] = v.raw or ""

    def anchored(self, a0: str, a1: str, page: Optional[int]) -> Optional[Tuple[int, str, str, int]]:
        """(page, wording sliced from the page text, status, start offset): the start anchor must be printed
        ONCE on the cited page; the end anchor is the first print after it (the same or one of the next three
        pages). The wording is the source text between them — never the model's text."""
        if len(a0.split()) < 2 or page not in self.page_raw:
            return None
        starts = find_spans(self.page_raw[page], a0)
        if len(starts) != 1:
            return None
        s, e, st = starts[0]
        if not a1 or G.compact(a1) == G.compact(a0):
            # a one-line provision: the start anchor IS the printed line — anchor text that stops mid-line is a
            # truncated provision (its end was never located), never stored as if it were the whole wording
            if self.page_raw[page][e:].split("\n", 1)[0].strip(" \t.,;:)"):
                return None
            return page, self.page_raw[page][s:e], st, s
        pos = self.order.index(page)
        tail = self.page_raw[page][s:]
        for nxt in self.order[pos + 1: pos + 4]:
            tail += "\n" + self.page_raw[nxt]
        ends = [x for x in find_spans(tail, a1) if x[0] >= e - s - 1]
        if not ends:
            return None
        end = ends[0]
        status = "verified" if st == "verified" and end[2] == "verified" else "fuzzy"
        wording = tail[:end[1]]
        return (page, wording, status, s) if len(wording) <= 30000 else None

    # ── core, program, subjects, locations, co-insurance, effects, references ─
    def _line_span(self, page: Optional[int], text: str) -> Optional[Tuple[int, int, str]]:
        """The best print of one line on `page` (a completed unit's first), or None."""
        spans = find_spans(self.page_raw.get(page, ""), str(text or "").strip()) if page in self.page_raw else []
        return min(spans, key=lambda x: (self._rank(self.pids_at(page, x[0])), x[0])) if spans else None

    def core_fact(self, cf: dict) -> None:
        f = _ws(cf.get("field"))
        if f not in CORE_FIELDS:
            self.note("CORE_FIELD_UNKNOWN", "core field %r is not in the contract — ignored" % f)
            return
        val = str(cf.get("value") or "").strip()
        if not val:
            return
        page = self._page(cf.get("page"))
        lines = [x.strip() for x in val.split("\n") if x.strip()]
        if not _lines_printed(val, self.ix.page_compact.get(page, "")):
            other = [n for n in self.order if _lines_printed(val, self.ix.page_compact[n])]
            self.quarantine_it("core", cf, "GROUNDING_PAGE_MISMATCH" if other else "UNGROUNDED_VALUE",
                               "core %s %r is not printed on page %s" % (f, val[:80], page), page, val)
            return
        first = self._line_span(page, lines[0])
        if first is None:
            self.quarantine_it("core", cf, "UNGROUNDED_VALUE", "core %s: its first line cannot be located as printed "
                               "on page %s" % (f, page), page, val)
            return
        if not self.gate(self.pids_at(page, first[0]), "core", cf, page, "GROUNDING_PAGE_MISMATCH", "core %s" % f):
            return
        # the value is the page's own text line by line (a line printed only with other spacing / commas keeps
        # the reader's rendering of it and is fuzzy)
        slices, status = [], first[2]
        for ln in lines:
            sp = self._line_span(page, ln)
            slices.append(self.page_raw[page][sp[0]:sp[1]] if sp else ln)
            status = "fuzzy" if (sp is None or sp[2] == "fuzzy") else status
        value = "\n".join(_ws(x) for x in slices)
        prev = self.core.get(f)
        if prev is not None:
            if G.compact(prev.value) != G.compact(value):
                self.note("FACT_CONFLICT", "%s printed as %r (p.%s) and %r (p.%s) — both reported, the first reading "
                          "stays the core fact" % (f, prev.value[:60], prev.origin.page, value[:60], page))
            return
        self._count(status)
        self.core[f] = M.Fact(value=value, origin=self.origin(page, status, quote=_ws(slices[0])))

    def program_fact(self, pr: Any) -> None:
        if not isinstance(pr, dict) or self.program is not None:
            return
        title = _ws(pr.get("title"))
        st = pg = raw = None
        if title:
            st, pg, raw, _c, pids, _a = self.locate(title, self._page(pr.get("page")) or self._find_page(title))
            if st is not None and not self.gate(pids, "program", pr, pg, "GROUNDING_PAGE_MISMATCH",
                                                "program title %r" % title[:60], level="window"):
                return
        fam = _ws(pr.get("family"))
        fams = O.values("program_family")
        tt = set(_nt(raw).split()) if st else set()
        names = lambda f: {w for w in _nt(f.replace("_", " ")).split() if w not in ("and", "of")}   # noqa: E731
        # S1 deterministic pass: the listed families whose own name the GROUNDED title prints
        det = [f for f in fams if tt and names(f) <= tt]
        if fam in fams and fam in det:
            term = fam
        elif len(det) == 1:
            term = det[0]
            if fam and fam != term:
                self.note("PROGRAM_FAMILY_DISAGREEMENT", "the read proposed %r, the printed title names %r" % (fam, term))
        else:
            if fam in fams:
                self.note("PROGRAM_FAMILY_UNSUPPORTED", "the read proposed %r, which the printed title does not "
                          "name — kept verbatim as unknown" % fam)
            verb = _ws(raw) if st else (fam if fam and fam not in fams else "")
            term = O.term("program_family", verb or "unknown")
            if O.is_known(term):
                term = O.UnknownTerm(verb)
        self.program = (term, self.origin(pg, st, quote=raw) if st else None)

    def subject(self, sp: dict) -> None:
        if not isinstance(sp, dict):
            return
        page = self._page(sp.get("page"))
        pv = sp.get("value") if isinstance(sp.get("value"), dict) else None
        vcell = self.ix.cells.get(_ws(pv.get("cell"))) if pv else None
        if vcell is not None:
            # an item's identifiers are verified in the item's OWN printed row (a short '1' or '2' is printed
            # everywhere on a page; in its row it identifies)
            scope = G.compact(" ".join(c.raw for c in self.lay.table(vcell.table_id).cells if c.row == vcell.row))
            page = vcell.page
        else:
            scope = self.ix.page_compact.get(page, "")
        ids: Dict[str, str] = {}
        for k, x in (sp.get("identifiers") or {}).items():
            if k not in M.Identifiers.__dataclass_fields__ or k == "aliases" or not _ws(x):
                continue
            cx = G.compact(x)
            if cx and cx in scope and (vcell is not None or len(cx) >= 3):
                ids[k] = _ws(x)
            elif cx and cx in scope:
                self.note("IDENTIFIER_UNVERIFIABLE", "%s %r is too short to verify outside its item's own printed row "
                          "— left out" % (k, x))
            else:
                self.quarantine_it("subject_identifier", {k: x}, "UNGROUNDED_VALUE",
                                   "identifier %s %r is not printed %s" % (k, x, "in its item's row" if vcell is not None
                                                                          else "on page %s" % page), page, x)
        desc = _ws(sp.get("description"))
        desc_ok = bool(desc) and G.compact(desc) in scope
        if not ids and not desc_ok:
            self.quarantine_it("subject", sp, "UNGROUNDED_VALUE", "no identifier or description of the item is printed "
                               "on page %s" % page, page)
            return
        if vcell is not None:
            pids = self.pids_of_cell(vcell)
        else:
            sp_ = self._line_span(page, desc if desc_ok else max(ids.values(), key=len))
            if sp_ is None:
                self.quarantine_it("subject", sp, "UNGROUNDED_VALUE", "the item cannot be located as printed on page %s"
                                   % page, page)
                return
            pids = self.pids_at(page, sp_[0])
        if not self.gate(pids, "subject", sp, page, "GROUNDING_PAGE_MISMATCH", "item %r" % (desc or ids)):
            return
        # two printed rows are two items, however alike their identifiers / description / value
        key = ("subj", page, vcell.table_id if vcell is not None else None, vcell.row if vcell is not None else None,
               tuple(sorted(ids.items())), G.compact(desc))
        if key in self.seen:
            return
        self.seen.add(key)
        sid = self.section_id(sp.get("section"))
        v = None
        if pv is not None:
            # the item's value is bound to the item by the grounded identifiers / description, not by a
            # label the value's own cell does not print (its row label is often a serial column)
            pv2 = {k: x for k, x in pv.items() if k != "label"}
            pv2["item"] = (ids.get("serial_number") or ids.get("asset_id") or ids.get("machine_no") or ids.get("wtg_id")
                           or ids.get("schedule_item_no") or "")
            v = self.value(pv2, "policy_si", sid_hint=sid)
            if v is not None and desc_ok:
                v.label = desc
                self.rows[v.vid]["row"]["description"] = desc
        sj = M.SubjectItem(subj_id=self._id("i"), subject_matter=O.term("subject_matter", _ws(sp.get("subject_matter"))
                                                                         or "other"),
                           origin=self.origin(page, "verified", cell=vcell.cell_id if vcell is not None else None,
                                              quote=desc if desc_ok else None), sid=sid,
                           property_category=O.term("property_category", _ws(sp.get("property_category")))
                           if _ws(sp.get("property_category")) else None,
                           identifiers=M.Identifiers(**ids, aliases=[desc] if desc_ok else []),
                           value_vid=v.vid if v is not None else None)
        self._count("verified")
        self.subjects.append(sj)
        self.rows[sj.subj_id] = {"list": "insured_items", "source_file": self.lay.doc_id,
                                 "row": {"identifier": next(iter(ids.values()), ""), "description": desc,
                                         "make": ids.get("make", ""), "amount": v.raw if v is not None else ""}}

    def location(self, lp: dict) -> None:
        if not isinstance(lp, dict) or not _ws(lp.get("address")):
            return
        page = self._page(lp.get("page"))
        addr = str(lp.get("address")).strip()
        first = self._line_span(page, addr.split("\n")[0]) if _lines_printed(addr, self.ix.page_compact.get(page, "")) \
            else None
        if first is None:
            self.quarantine_it("location", lp, "UNGROUNDED_VALUE", "location %r is not printed on page %s" % (addr[:60], page), page)
            return
        if not self.gate(self.pids_at(page, first[0]), "location", lp, page, "GROUNDING_PAGE_MISMATCH", "location"):
            return
        key = ("loc", G.compact(addr))
        if key in self.seen:
            return
        self.seen.add(key)
        self._count(first[2])
        self.locations.append(M.Location(loc_id=self._id("L"), kind=O.term("location_type", _ws(lp.get("kind")) or "location"),
                                         address=addr, origin=self.origin(page, first[2],
                                                                          quote=self.page_raw[page][first[0]:first[1]])))

    def share(self, cp: dict) -> None:
        """A co-insurer and its share AS PRINTED: the share is the one percentage its printed row / quote
        carries (the code reads it; the reader's string is only compared). Never reduces a sum insured."""
        if not isinstance(cp, dict) or not _ws(cp.get("insurer")):
            return
        page = self._page(cp.get("page"))
        cell = self.ix.cells.get(_ws(cp.get("cell")))
        if cell is not None:
            row = [c for c in self.lay.table(cell.table_id).cells if c.row == cell.row]
            ev, pg, st, pids = " | ".join(c.raw for c in sorted(row, key=lambda c: c.col)), cell.page, "verified", \
                self.pids_of_cell(cell)
        else:
            st, pg, ev, _c, pids, _a = self.locate(_ws(cp.get("quote")) or _ws(cp.get("insurer")), page)
        if st is None or G.compact(cp.get("insurer")) not in G.compact(ev or ""):
            self.quarantine_it("co_insurance", cp, "UNGROUNDED_VALUE", "co-insurer %r is not printed in its evidence"
                               % _ws(cp.get("insurer")), page)
            return
        if not self.gate(pids, "co_insurance", cp, pg, "GROUNDING_PAGE_MISMATCH", "co-insurer"):
            return
        printed = [x for x in N.scan_numbers(ev) if x.kind == "percentage" and x.normalized is not None]
        share = float(printed[0].normalized) if len(printed) == 1 else None
        told = [x for x in N.scan_numbers(_ws(cp.get("share"))) if x.normalized is not None]
        if share is None and printed:
            self.note("FACT_CONFLICT", "co-insurer %r: its evidence prints %d percentages — share left unread"
                      % (_ws(cp.get("insurer"))[:60], len(printed)))
        elif share is not None and told and float(told[0].normalized) != share:
            self.note("NUMERIC_CONFLICT", "co-insurer %r: the read said %s, the evidence prints %s%% — the printed share "
                      "is kept" % (_ws(cp.get("insurer"))[:60], _ws(cp.get("share")), printed[0].normalized))
        role = _ws(cp.get("role")).lower()
        # a role is kept only where the evidence prints THAT role (never 'leader' on a row printing 'Follower')
        role = role if role in ("leader", "follower") and re.search(r"\b" + role[:4], ev or "", re.I) else None
        self._count(st)
        self.shares.append(M.CoInsuranceShare(insurer=_ws(cp.get("insurer")), share_pct=share, role=role,
                                              origin=self.origin(pg, st, cell=cell.cell_id if cell is not None else None,
                                                                 quote=_ws(ev)[:200])))

    def effect(self, ep: dict) -> None:
        """Endorsement EVIDENCE for P4 (never a relation here): target, original / revised values,
        effective dates, scope, policy number and the modifying words — each kept only where printed."""
        if not isinstance(ep, dict):
            return
        typ = _ws(ep.get("type")).lower()
        w = ep.get("wording") if isinstance(ep.get("wording"), dict) else {}
        st, pg, raw, code, pids, _a = self.locate(_ws(w.get("quote")), self._page(w.get("page")))
        if typ not in EFFECT_TYPES or st is None:
            self.quarantine_it("effect", ep, code or "UNGROUNDED_VALUE", "effect %r: %s" % (
                typ, "not a listed effect type" if typ not in EFFECT_TYPES else "its modifying wording is not printed"),
                self._page(w.get("page")))
            return
        if not self.gate(pids, "effect", ep, pg, "GROUNDING_PAGE_MISMATCH", "effect wording"):
            return
        # each part is kept only where the effect's OWN page prints it (a date / number printed elsewhere in the
        # document is not this change's date / policy number)
        here = self.ix.page_compact.get(pg, "")
        printed = lambda x: bool(_ws(x)) and G.compact(x) in here        # noqa: E731
        out = {"type": typ, "wording": raw, "page": pg, "grounding": st, "strength": "candidate",
               "target": _ws(ep.get("target")) if printed(ep.get("target")) else "",
               "scope": _ws(ep.get("scope")) if printed(ep.get("scope")) else "",
               "effective_from": _ws(ep.get("effective_from")) if printed(ep.get("effective_from")) else "",
               "effective_to": _ws(ep.get("effective_to")) if printed(ep.get("effective_to")) else "",
               "policy_no": _ws(ep.get("policy_no")) if printed(ep.get("policy_no")) else ""}
        for k in ("original", "revised"):
            v = self.value(ep[k], "unknown") if isinstance(ep.get(k), dict) else None
            out[k] = v.vid if v is not None else ""
        missing = [k for k in ("target", "effective_from", "revised") if not out[k]]
        if missing:
            out["missing"] = missing
        self._count(st)
        self.effects.append(out)

    def reference(self, rp: dict, from_: Optional[str] = None) -> None:
        if not isinstance(rp, dict) or not _ws(rp.get("text")):
            return
        st, pg, raw, code, pids, _a = self.locate(_ws(rp.get("quote")) or _ws(rp.get("text")), self._page(rp.get("page")))
        if st is None:
            self.quarantine_it("reference", rp, code, "reference %r is not printed" % _ws(rp.get("text")),
                               self._page(rp.get("page")))
            return
        if not self.gate(pids, "reference", rp, pg, "GROUNDING_PAGE_MISMATCH", "reference"):
            return
        # ONE printed reference is ONE record (the reader listing it and a value / provision citing it are the
        # same print); the same words printed twice are two references
        pos = (pg, _a)
        prev = self.ref_at.get(pos)
        if prev is not None:
            if from_ and prev.from_ is None:
                prev.from_ = from_
            return
        tt = rp.get("target_type") if rp.get("target_type") in O.values("reference_target_type") else "document"
        self.ref_at[pos] = M.Reference(text=_ws(raw), target_type=tt, resolution_status="unresolved",
                                       from_=from_, rid=self._id("r"))
        self.references.append(self.ref_at[pos])

    # ── one reply ────────────────────────────────────────────────────────────
    def absorb(self, obj: dict, window: Set[str], done: Set[str], keys: Dict[str, str]) -> None:
        """One reply's records, each ADMITTED by its evidence's unit (class docstring). Sections were taken
        first, over every reply (section_keys), so a record can name a section any reply printed."""
        self.window, self.done, self.keys = set(window), set(done), dict(keys)
        dr = obj.get("document_role") or {}
        if isinstance(dr, dict) and _ws(dr.get("role")) and _ws(dr.get("role")) != self.rt["role"]:
            self.note("ROLE_DISAGREEMENT", "the read proposed role %r; the S0 role %r routes the document (never "
                      "promoted by the model)" % (_ws(dr.get("role")), self.rt["role"]))
        self.program_fact(obj.get("program"))
        for cf in obj.get("core") or []:
            if isinstance(cf, dict):
                self.core_fact(cf)
        for pv in obj.get("values") or []:
            self.value(pv)
        for pp in obj.get("provisions") or []:
            self.provision(pp)
        for sp in obj.get("subjects") or []:
            self.subject(sp)
        for lp in obj.get("locations") or []:
            self.location(lp)
        for cp in obj.get("co_insurance") or []:
            self.share(cp)
        for ep in obj.get("effects") or []:
            self.effect(ep)
        for rp in obj.get("references") or []:
            self.reference(rp)

    # ── the document model ───────────────────────────────────────────────────
    def _overlaps(self) -> None:
        """A present provision whose anchored wording runs over the START of another indexed provision spans
        two provisions: its anchors do not locate ONE provision -> ANCHOR_UNGROUNDED (the provision it ran
        over keeps its own record)."""
        bad = {}
        for a0, a1, pid in self.spans:
            inner = [q for b0, _b1, q in self.spans if q != pid and a0 < b0 < a1]
            if inner:
                bad[pid] = inner[0]
        if not bad:
            return
        byid = {x.pid: x for x in self.provisions}
        for pid, other in bad.items():
            x = byid[pid]
            self.quarantine_it("provision", {"type": x.provision_type, "title": x.title, "anchor_start": x.anchor_start,
                                             "anchor_end": x.anchor_end, "page": x.origin.page}, "ANCHOR_UNGROUNDED",
                               "the anchors of %r span another indexed provision (%r) — not ONE provision"
                               % (x.title[:60], byid[other].title[:60]), x.origin.page)
            self.rows.pop(pid, None)
        self.provisions = [x for x in self.provisions if x.pid not in bad]
        for r in self.references:
            if r.from_ in bad:
                r.from_ = None

    def build(self, incomplete: List[str]) -> M.PolicyModel:
        self._overlaps()
        prog = self.program[0] if self.program else O.UnknownTerm("unknown")
        secs = list(self.sections.values())
        if O.is_known(prog):
            level = "known_family" if all(O.is_known(s.family) for s in secs) else "known_family_unknown_section"
        else:
            level = "unknown_family_known_interest" if any(s.interest != "other" for s in secs) else "fully_unknown"
        core = M.PolicyCore()
        other = []
        for f, fact in self.core.items():
            attr = _CORE_ATTR.get(f)
            if f == "risk_location":
                core.risk_locations.append(fact)
            elif attr:
                setattr(core, attr, fact)
            else:
                other.append(M.NamedFact(name=f, value=fact.value, origin=fact.origin))
        core.other = other
        if self.shares:
            core.co_insurance = M.CoInsurance(shares=self.shares)
        doc = M.PolicyDocument(doc=self.lay.doc_id, role=self.rt["role"], page_count=len(self.lay.pages),
                               subrole=O.term("document_subrole", self.rt["subrole"]) if self.rt.get("subrole") else None)
        pm = M.PolicyModel(program_family=prog, recognition_level=level, documents=[doc], sections=secs,
                           values=self.values, provisions=self.provisions, subjects=self.subjects,
                           locations=self.locations, references=self.references, core=core if core.to_dict() else None,
                           quarantine=self.quarantine, incomplete_units=list(incomplete))
        try:
            return M.PolicyModel.from_dict(json.loads(json.dumps(pm.to_dict())))
        except (M.ModelError, O.OntologyError) as e:
            raise ExtractError("the native read of %s is not a valid policy model: %s" % (self.lay.doc_id, e))


def _level(x: Any) -> int:
    try:
        return max(1, min(3, int(x)))
    except (TypeError, ValueError):
        return 1


def _limit_type(pv: dict, pct, figs, state: str) -> str:
    lt = _ws(pv.get("limit_type"))
    if pct:
        return "percentage"
    if lt in ("time", "multiple_of_excess"):
        return lt
    return "monetary" if figs and state in ("figure", "declared_zero") else "wording"


def _row_list(concept: str) -> str:
    return {"deductible": "excess", "cover_indicator": "coverage_status", "premium_tax": "premium",
            "sublimit": "limits", "addon_limit": "limits", "liability_limit": "limits"}.get(concept, "sum_insured_rows")


def _value_kind(concept: str) -> str:
    return {"sublimit": "sub_limit", "addon_limit": "sub_limit", "liability_limit": "loi"}.get(concept, "main_si")


# ═════════════════════════════════════════════════════════════════════════════
# One document: windows, completion, bounded recovery, grounding
# ═════════════════════════════════════════════════════════════════════════════
Call = Callable[[str, str, int], Tuple[str, bool]]      # (prompt, cached prefix, max_tokens) -> (text, complete)


def _index_gaps(layout: LY.LayoutDocument, parts: List[_Part], obj: dict) -> List[str]:
    """Wording-index exhaustiveness: a completed part printing substantive wording (>= 200 characters of
    paragraph text) with NO provision anchored inside it, that the reply did not declare provision-free
    ('units_without_provisions'), is a gap — read again, never a silently partial index."""
    declared = {_ws(u) for u in obj.get("units_without_provisions") or [] if isinstance(u, str)}
    raw = {p.page_no: p.raw_text for p in layout.pages}
    starts: Dict[int, List[int]] = {}
    for pp in obj.get("provisions") or []:
        if not isinstance(pp, dict):
            continue
        try:
            pg = int(pp.get("page"))
        except (TypeError, ValueError):
            continue
        a0 = _ws(pp.get("anchor_start")) or _ws(pp.get("quote")) or _ws(pp.get("title"))
        if pg in raw and a0:
            starts.setdefault(pg, []).extend(s for s, _e, _st in find_spans(raw[pg], a0))
    gaps = []
    for p in parts:
        if p.pid in declared:
            continue
        blocks = [layout.block(b) for b in p.block_ids]
        text = " ".join(b.raw for b in blocks if b is not None and b.kind in ("paragraph", "table_raw_fallback"))
        if len(_ws(text)) < 200:
            continue
        if not any(b is not None and any(b.start <= s < b.end for s in starts.get(b.page, [])) for b in blocks):
            gaps.append(p.pid)
    return gaps


def read_document(doc_id: str, pages: List[dict], call: Call, *, max_chars: int = PART_MAX_CHARS,
                  window_chars: Optional[int] = None,
                  window_parts: Optional[int] = None, window_table_rows: Optional[int] = None,
                  max_depth: int = RECOVERY_MAX_DEPTH, max_calls: int = RECOVERY_MAX_CALLS,
                  workers: int = 1, layout: Optional[LY.LayoutDocument] = None) -> DocumentRead:
    """The native read of ONE document. Every unit of every window is either COMPLETED by a usable reply
    (provider AND parser completion, and the unit listed in 'units_completed') or named in
    `incomplete_units` — never silently skipped, never half-kept (unit admission, _Grounder).

    Bounded recovery (the repository's completion contract, the doc_repo M-1 bound per ORIGINAL window:
    `max_depth` levels, `max_calls` calls): an UNUSABLE reply (truncated / empty / malformed / not the
    contract shape) is diagnostic only and its request is DECOMPOSED — halved by units, a lone unit halved
    by its blocks / table rows; a usable reply that left units unread has exactly those units read again
    (a smaller request), or decomposed when it completed none. The same request is never re-sent."""
    lay = layout or layout_for(doc_id, pages)
    rt = route(lay)
    out = DocumentRead(doc_id, rt)
    if not rt["read"]:
        return out
    mode = rt["mode"]
    parts = parts_for(lay, max_chars)
    atomic_oversize: List[dict] = []
    if mode == "full":
        parts, atomic_oversize = requestable_parts(lay, parts, window_chars or WINDOW_CHARS[mode])
    out.units = [p.pid for p in parts]
    if atomic_oversize:
        out.incomplete_units = [x["part_id"] for x in atomic_oversize]
        out.stats = {"windows": 0, "calls": 0, "window_chars": window_chars or WINDOW_CHARS[mode],
                     "oversized_atomic_units": atomic_oversize}
        return out
    win_chars = window_chars or WINDOW_CHARS[mode]
    wins = windows_for(parts, win_chars,
                       WINDOW_PARTS[mode] if window_parts is None else window_parts,
                       WINDOW_TABLE_ROWS[mode] if window_table_rows is None else window_table_rows)
    lock = threading.Lock()
    counter = [0]
    diag: List[str] = []

    def decompose(win: List[_Part]) -> List[List[_Part]]:
        if len(win) > 1:
            return [win[:len(win) // 2], win[len(win) // 2:]]
        return [[x] for x in split_part(lay, win[0])]

    def run(win: List[_Part], budget: List[int], depth: int):
        """-> ([(reply, request parts, completed unit ids)], [(unit id, why not completed)])"""
        with lock:
            if budget[0] <= 0:
                return [], [(p.pid, "recovery budget exhausted") for p in win]
            budget[0] -= 1
            counter[0] += 1
        text, complete = call(build_prompt(rt["role"], rt["subrole"], mode, win), READ_RULES, MAX_TOKENS[mode])
        obj, why = parse_reply(text) if complete else (None, "the provider stopped before the end (truncated / empty)")
        if obj is None:
            SR.fail("STRICT_POLICY_READ_INCOMPLETE")
            pieces = decompose(win) if depth < max_depth else []
            if len(pieces) > 1:
                res, miss = [], []
                for piece in pieces:
                    a, am = run(piece, budget, depth + 1)
                    res, miss = res + a, miss + am
                return res, miss
            return [], [(p.pid, why) for p in win]
        ids = {p.pid for p in win}
        named = [_ws(u) for u in obj.get("units_completed") or []]
        unknown = sorted(set(named) - ids)
        if unknown:
            diag.append("P8_UNIT_UNKNOWN: %s — the reply named unit(s) %s its request did not carry — ignored"
                        % (doc_id, ", ".join(unknown)))
        done = set(named) & ids
        if mode == "index":
            done -= set(_index_gaps(lay, [p for p in win if p.pid in done], obj))
        missing = [p for p in win if p.pid not in done]
        got = [(obj, list(win), done)]
        if not missing:
            return got, []
        SR.fail("STRICT_POLICY_UNITS_INCOMPLETE")
        if depth < max_depth:
            # a smaller request (only what was left unread) — or, when nothing was completed, decomposition:
            # the identical request is never re-sent
            pieces = [missing] if len(missing) < len(win) else decompose(missing)
            if pieces and (len(pieces) > 1 or len(pieces[0]) < len(win)):
                res, miss = list(got), []
                for piece in pieces:
                    a, am = run(piece, budget, depth + 1)
                    res, miss = res + a, miss + am
                return res, miss
        return got, [(p.pid, "not completed by the reply" if p.pid not in set(named) else
                      "wording index gap: no provision anchored in it and not declared provision-free") for p in missing]

    def one(win):
        return run(win, [max_calls], 0)

    results = []
    if wins:
        results.append(one(wins[0]))                       # serial prime: the rules prefix is cached once
        if len(wins) > 1:
            with ThreadPoolExecutor(max_workers=1 if SR.enabled() else max(1, min(workers, len(wins) - 1))) as ex:
                results += list(ex.map(one, wins[1:]))
    replies = [r for got, _miss in results for r in got]   # window order: deterministic whatever finishes first
    g = _Grounder(lay, rt, parts + [p for _o, ps, _d in replies for p in ps if "/" in p.pid])
    keys = [g.section_keys(obj, {p.pid for p in ps}, done) for obj, ps, done in replies]
    for (obj, ps, done), k in zip(replies, keys):
        g.absorb(obj, {p.pid for p in ps}, done, k)
    completed = {u for _o, _ps, done in replies for u in done}
    incomplete: List[str] = []
    for _got, miss in results:
        for pid, why in miss:
            if pid not in incomplete and pid not in completed:
                incomplete.append(pid)
                g.note("P8_UNIT_INCOMPLETE", "unit %s: %s — its content is NOT in the model" % (pid, why))
    g.notes += sorted(set(diag))
    out.policy = g.build(incomplete)
    out.rows, out.effects, out.notes = g.rows, g.effects, g.notes
    out.incomplete_units, out.calls = incomplete, counter[0]
    out.stats = {"windows": len(wins), "window_chars": win_chars, "units": len(parts), "grounding": dict(g.grounding),
                 "values": len(g.values), "provisions": len(g.provisions), "quarantined": len(g.quarantine),
                 "sections": len(g.sections), "subjects": len(g.subjects), "admission": dict(g.admission),
                 "replies": len(replies)}
    return out


# ═════════════════════════════════════════════════════════════════════════════
# The ONE-WAY back-compat projection (PolicyModel -> the shapes current code reads)
# ═════════════════════════════════════════════════════════════════════════════
def legacy_fields(read: DocumentRead, profile: str = "") -> Tuple[Dict[str, Any], Dict[str, str]]:
    """(flat fields incl. `policy_structure`, field_pages): a ONE-WAY projection of the native model into
    the shapes code outside the engine still reads (the v1 flat policy facts, the v1 `policy_structure`
    lists, the Fire read's keys). Never the source of truth under v2 — the engine reads the native model
    (`policy_read`) and never converts this projection back — and never a claim decision: no applicable
    excess / deductible_excess, no chosen sum insured, no relevance. Only what the model holds is written:
    a key the policy did not state is absent, never filled."""
    p = read.policy
    flat: Dict[str, Any] = {}
    fp: Dict[str, str] = {}
    if p is None:
        return flat, fp
    facts: Dict[str, M.Fact] = {}
    if p.core is not None:
        for f, attr in _CORE_ATTR.items():
            x = getattr(p.core, attr, None)
            if x is not None:
                facts[f] = x
        if p.core.risk_locations:
            facts["risk_location"] = p.core.risk_locations[0]
        for nf in p.core.other:
            facts[nf.name] = M.Fact(value=nf.value, origin=nf.origin)
    for f, x in facts.items():
        flat[f] = x.value
        fp[f] = str(x.origin.page or "")
    fire = profile == "fire"
    if fire and "occupancy" in flat:
        flat["fire_occupancy"] = flat["occupancy"]
        fp["fire_occupancy"] = fp["occupancy"]
    vals = {v.vid: v for v in p.values}
    secs = {s.sid: s for s in p.sections}
    lst = lambda t: [x for x in p.provisions if PROVISION_LIST.get(x.provision_type) == t]      # noqa: E731
    if read.effects:
        flat["endorsement_effect"] = [e["wording"] for e in read.effects]
    si_rows: List[dict] = []
    done_secs: Set[Optional[str]] = set()
    for v in p.values:
        if v.value_concept not in _SI_CONCEPTS + ("sublimit", "liability_limit"):
            continue
        if v.sid not in done_secs and v.sid:
            done_secs.add(v.sid)
            si_rows.append({"sl_no": "", "description": secs[v.sid].title, "amount": "", "level": 0,
                            "section": secs[v.sid].title, "value_kind": "main_si"})
        row = (read.rows.get(v.vid) or {}).get("row") or {}
        si_rows.append({"sl_no": row.get("sl_no", ""), "description": v.label, "amount": v.raw or "",
                        "level": row.get("level", 1), "section": secs[v.sid].title if v.sid else "",
                        "source_label": v.label, "value_kind": _value_kind(v.value_concept),
                        "source_pages": str(v.origin.page or "")})
    ps: Dict[str, Any] = {}
    excess = [{"claim_type": v.label, "text": v.raw or "", "section": secs[v.sid].title if v.sid else "",
               "source_pages": str(v.origin.page or "")} for v in p.values if v.value_concept == "deductible"]
    linked = {x.limit_vid for x in p.provisions if x.limit_vid}

    def items(t):
        out = [{"name": x.title, "code": x.code or "", "kind": "item",
                "limit": (vals[x.limit_vid].raw or "") if x.limit_vid in vals else "",
                "source_pages": str(x.origin.page or "")} for x in lst(t)]
        if t == "addon_covers":        # an add-on limit printed as a schedule row of its own (no provision)
            out += [{"name": v.label, "code": "", "kind": "item", "limit": v.raw or "",
                     "source_pages": str(v.origin.page or "")}
                    for v in p.values if v.value_concept == "addon_limit" and v.vid not in linked]
        return out
    if fire:
        ff = {k: flat[k] for k in ("insured", "insurer", "policy_no", "type_of_policy", "policy_period",
                                   "risk_location", "occupancy") if k in flat}
        if ff:
            ps["facts"] = ff
        ps["sum_insured_rows"] = si_rows
        ps["excess"] = excess
        ps["property_definitions"] = [{"name": x.title, "definition": x.wording} for x in p.provisions
                                      if x.provision_type == "definition" and x.wording]
        ps["insured_items"] = [{"identifier": ((read.rows.get(s.subj_id) or {}).get("row") or {}).get("identifier", ""),
                                "description": ((read.rows.get(s.subj_id) or {}).get("row") or {}).get("description", ""),
                                "make": (s.identifiers.make if s.identifiers else "") or "", "year": "",
                                "amount": vals[s.value_vid].raw if s.value_vid in vals else ""} for s in p.subjects]
        ps["section_terms"] = [{"section": secs[x.sid].title, "kind": _FIRE_TERM_KIND.get(x.provision_type, "qualifier"),
                                "text": x.wording or x.title,
                                "limit": (vals[x.limit_vid].raw or "") if x.limit_vid in vals else ""}
                               for x in p.provisions if x.sid in secs and x.provision_type != "definition"]
    else:
        ps["sum_insured_rows"] = si_rows
        ps["excess"] = excess
        for t in ("clauses", "warranties", "conditions", "exclusions", "addon_covers"):
            ps[t] = items(t)
        ps["coverage_status"] = {v.label: v.raw for v in p.values if v.value_concept == "cover_indicator" and v.raw}
        ps["premium"] = {v.label: v.raw for v in p.values if v.value_concept == "premium_tax" and v.raw}
        if p.core is not None and p.core.co_insurance is not None:
            ps["co_insurance"] = [{"sl_no": str(i), "insurer": s.insurer, "office": "",
                                   "share": ("%g%%" % s.share_pct) if s.share_pct is not None else "",
                                   "role": s.role or ""} for i, s in enumerate(p.core.co_insurance.shares, 1)]
        flat["clause_names"] = [x.title for x in lst("clauses")]
        flat["warranties"] = [x.wording or x.title for x in lst("warranties")]
        flat["conditions"] = [x.wording or x.title for x in lst("conditions")]
        flat["exclusions"] = [x.wording or x.title for x in lst("exclusions")]
        flat["covers"] = [x["name"] for x in items("addon_covers")]
        if ps.get("co_insurance"):
            flat["co_insurance"] = [{"insurer": r["insurer"], "share": r["share"]} for r in ps["co_insurance"]]
    ps = {k: v for k, v in ps.items() if v}
    if read.incomplete_units:
        ps["_incomplete_windows"] = list(read.incomplete_units)
    if ps:
        flat["policy_structure"] = ps
    return {k: v for k, v in flat.items() if v not in ([], "", None, {})}, fp


# ═════════════════════════════════════════════════════════════════════════════
# The case: native reads merged, P4 relations / references, policy state -> Conversion
# ═════════════════════════════════════════════════════════════════════════════
POLICY_DOC_TYPES = ("POLICY", "ENDORSEMENT")


def read_pages(pages: List[dict]) -> List[dict]:
    """The page list a read is made from: page order, every page's text stripped, empty pages left out —
    the pipeline's own page list (report_prefetch._get_all_pages), so a layout re-built from the stored
    text is the layout the read grounded against (build_conversion checks it against the src_hash)."""
    out = []
    for p in sorted(pages or [], key=lambda x: int(x.get("page_no") or 0)):
        t = str(p.get("text") or "").strip()
        if t:
            out.append({"page_no": int(p.get("page_no")), "text": t, "method": p.get("method") or ""})
    return out


def _text_hash(pages: List[dict]) -> str:
    """doc_repo's src_hash of the same page list (md5 of the page texts joined by one space)."""
    return hashlib.md5(" ".join(p["text"] for p in read_pages(pages)).encode("utf-8", "ignore")).hexdigest()


def has_native_read(d: dict) -> bool:
    """The document went through the native P8 path: a `policy_read` record is stored, whatever its state.
    Only a document WITHOUT one is a v1-era (legacy) document; a broken native record is never legacy."""
    return "policy_read" in (d or {})


def native_valid(pr: Any) -> bool:
    """A stored native read carries its PolicyModel payload and loads (read_document always builds one): a
    missing / None / empty / unloadable `policy` is a malformed native read, never a model to fabricate."""
    try:
        return (isinstance(pr, dict) and isinstance(pr.get("policy"), dict) and bool(pr["policy"])
                and DocumentRead.from_dict(pr).policy is not None)
    except Exception:
        return False


def read_current(d: dict) -> bool:
    """A v1-era record (NO native read) is not judged here: True. A stored native read is current only when
    its payload is valid (native_valid) AND it was made by THIS reader version (EXTRACT_VERSION); a stale or
    malformed one is read again (doc_repo) and never merged as current (build_conversion) — and never
    reinterpreted as a v1-era document (A75)."""
    if not has_native_read(d):
        return True
    pr = d["policy_read"]
    return native_valid(pr) and pr.get("version") == EXTRACT_VERSION


def doc_state(name: str, d: dict, pages: Optional[List[dict]] = None) -> str:
    """One policy-class document under v2: 'native' (a native read record is stored — valid or not; an
    invalid / stale one is refused by build_conversion, never converted), 'claim' (S0 does not read it as a
    contract — claim / identity evidence), 'legacy' (a document S0 reads that carries NO native read, only
    a v1-era extraction)."""
    if has_native_read(d):
        return "native"
    rt = (d or {}).get("policy_route")
    if isinstance(rt, dict) and "read" in rt:
        return "legacy" if rt.get("read") else "claim"
    if pages and read_pages(pages):
        return "legacy" if route(layout_for(name, read_pages(pages)))["read"] else "claim"
    return "legacy"


def native_status(repo: dict, pages: Optional[Dict[str, List[dict]]] = None) -> str:
    """'native' — the case's policy documents were extracted under v2 and each one S0 reads carries its
    native read; 'partial' — some carry only a v1-era extraction; 'legacy' — no document carries a v2
    record (the P7 converter's case, unchanged)."""
    docs = (repo or {}).get("documents") or {}
    names = [n for n, t in ((repo or {}).get("doc_types") or {}).items() if str(t).upper() in POLICY_DOC_TYPES]
    if not any(isinstance((docs.get(n) or {}).get("policy_route"), dict) or has_native_read(docs.get(n) or {})
               for n in names):
        return "legacy"
    states = [doc_state(n, docs.get(n) or {}, (pages or {}).get(n)) for n in names]
    return "partial" if "legacy" in states else "native"


def _cross_doc_section(s: M.Section, doc_id: str, own: List[M.Section], kept: Dict[str, M.Section],
                       sec_doc: Dict[str, str], notes: List[str]) -> Optional[M.Section]:
    """The kept section (of ANOTHER document) that `s` is, or None (kept as its own section). Another
    document's heading path is its own structure, so across documents the path decides only when both
    documents print the same one; otherwise the title must name exactly ONE section in each document and
    the interest / subject matters must agree. Anything else is ambiguous: both are kept (a same-title
    section in an endorsement is a separate representation — its effect is P4's, never a merge that
    supersedes). Sections of ONE document were told apart by its read and are never merged here."""
    cands = [k for k in kept.values() if sec_doc[k.sid] != doc_id and same_section(k, s, by_path=False)]
    if not cands:
        return None
    exact = [k for k in cands if s.path and k.path and _path_key(k.path) == _path_key(s.path)]
    if len(exact) == 1:
        return exact[0]
    t = _nt(s.title)
    if len(cands) == 1 and sum(_nt(x.title) == t for x in own) == 1 and sum(
            _nt(x.title) == t for x in kept.values() if sec_doc[x.sid] == sec_doc[cands[0].sid]) == 1:
        return cands[0]
    line = ("SECTION_IDENTITY_AMBIGUOUS: section '%s' of %s could be %s — kept apart, never merged by its title"
            % (_ws(s.title), doc_id or "the v1-era extraction", ", ".join(k.sid for k in cands)))
    if line not in notes:
        notes.append(line)
    return None


def build_conversion(repo: dict, pages: Dict[str, List[dict]], loss_date: Optional[str] = None):
    """The case's native reads -> ONE adapter.Conversion. The native model IS the policy model: it is never
    projected into the v1 shape and converted back. A policy document that carries only a v1-era extraction
    (a case partly read before P8) is converted by the P7 converter ON ITS OWN and merged record by record;
    a document S0 does not read is claim evidence and not in the model. Sections merge across documents
    only where their identity allows ONE answer (_cross_doc_section) — never by the printed title alone; every record keeps its own origin; P4 relations / references and the policy state are
    computed ONCE over every policy document's page text and mapped onto the grounded values; the reader's
    references resolve only against this case's own printed provisions (never a catalogue)."""
    from backend.policy_engine import adapter as AD
    from backend.policy_engine import reconcile as RC
    from backend.policy_engine import state as ST
    conv = AD.Conversion()
    conv.source = "p8_native"
    docs = (repo or {}).get("documents") or {}
    dtypes = (repo or {}).get("doc_types") or {}
    pages = pages or {}
    names = sorted(n for n, t in dtypes.items() if str(t).upper() in POLICY_DOC_TYPES)
    reads: List[DocumentRead] = []
    legacy: List[str] = []
    for name in names:
        st = doc_state(name, docs.get(name) or {}, pages.get(name))
        if st == "native":
            pr = docs[name]["policy_read"]
            if not native_valid(pr):
                # A75: a native record without its PolicyModel payload is corrupt — never legacy input
                raise ExtractError("%s: its stored native read is malformed (no loadable PolicyModel payload) — "
                                   "re-extract it; a broken native read is never converted as a v1-era document"
                                   % name)
            if not read_current(docs[name]):
                raise ExtractError("%s: its stored native read is version %r, this reader is %r — re-extract it; "
                                   "an old read is never merged as current" % (name, pr.get("version"), EXTRACT_VERSION))
            reads.append(DocumentRead.from_dict(docs[name]["policy_read"]))
        elif st == "legacy":
            legacy.append(name)
    order = {"schedule": 0, "endorsement": 1, "annexure": 1, "declaration": 2, "policy_candidate": 2, "wording": 3}
    reads.sort(key=lambda r: (order.get(r.route.get("role"), 5), r.doc_id))
    models: List[Tuple[str, M.PolicyModel]] = [(r.doc_id, r.policy) for r in reads]
    lconv = None
    if legacy:
        lconv = AD.convert_v1({"documents": {n: docs.get(n) or {} for n in legacy},
                               "doc_types": {n: dtypes[n] for n in legacy}}, pages, loss_date)
        conv.limitations.append("V2_READ_PARTIAL: %s carry only a v1-era extraction — converted by the P7 converter "
                                "and merged with the native reads (rebuild the case's extraction for a native read)"
                                % ", ".join(legacy))
        # its relation / reference findings are recomputed below over EVERY policy document
        conv.limitations += [x for x in lconv.limitations if not x.startswith(("V1_UNREAD_RELATIONS", "UNLINKED_REFERENCE"))]
        conv.rows.update(lconv.rows)
        for k, n in (lconv.stats.get("grounding") or {}).items():
            conv.stats["grounding"][k] = conv.stats["grounding"].get(k, 0) + n
        for k, x in (lconv.stats.get("documents") or {}).items():
            conv.stats["documents"][k] = dict(x, source="v1_conversion")
        models.append(("", lconv.policy))
    sections: Dict[str, M.Section] = {}
    sec_map: Dict[str, str] = {}
    sec_doc: Dict[str, str] = {}                     # kept section -> the document (model) it came from
    values, provisions, subjects, locations, quarantine = [], [], [], [], []
    documents, incomplete = [], []
    reader_refs: List[M.Reference] = []
    for doc_id, p in models:
        documents += p.documents
        for s in p.sections:
            keep = _cross_doc_section(s, doc_id, p.sections, sections, sec_doc, conv.limitations)
            if keep is not None:
                sec_map[s.sid] = keep.sid
                if keep.insuring_status == "unknown" and s.insuring_status != "unknown":
                    keep.insuring_status, keep.status_origin = s.insuring_status, s.status_origin
                continue
            sec_map[s.sid], sec_doc[s.sid] = s.sid, doc_id
            sections[s.sid] = s
        for v in p.values:
            v.sid = sec_map.get(v.sid, v.sid) if v.sid else None
            if v.scopes:
                v.scopes.section_scope = [sec_map.get(x, x) for x in v.scopes.section_scope]
            values.append(v)
        for x in p.provisions:
            x.sid = sec_map.get(x.sid, x.sid) if x.sid else None
            if x.scopes:
                x.scopes.section_scope = [sec_map.get(y, y) for y in x.scopes.section_scope]
            provisions.append(x)
        for sj in p.subjects:
            sj.sid = sec_map.get(sj.sid, sj.sid) if sj.sid else None
            subjects.append(sj)
        locations += p.locations
        quarantine += p.quarantine
        if doc_id:                                       # a native read: its own references are records
            reader_refs += p.references
            incomplete += ["%s:%s" % (doc_id, u) for u in p.incomplete_units]
        else:                                            # the P7 converter's own named holes (v1 windows)
            incomplete += list(p.incomplete_units)
    for r in reads:
        conv.rows.update(r.rows)
        conv.limitations += r.notes
        if r.incomplete_units:
            # the read record's own holes fail the case closed even where its stored model does not list them
            incomplete += [u for u in ("%s:%s" % (r.doc_id, x) for x in r.incomplete_units) if u not in incomplete]
            conv.limitations.append("P8_INCOMPLETE_UNITS: %s units %s were not completed by the read — their content "
                                    "is not in the model" % (r.doc_id, ", ".join(r.incomplete_units)))
        conv.stats["documents"][r.doc_id] = {"role": r.route.get("role"), "calls": r.calls, "source": "p8_native",
                                             **r.stats}
        for k, n in (r.stats.get("grounding") or {}).items():
            conv.stats["grounding"][k] = conv.stats["grounding"].get(k, 0) + n
    core = next((r.policy.core for r in reads if r.policy.core is not None
                 and r.route.get("role") in ("schedule", "policy_candidate", "endorsement")), None)
    if core is None and lconv is not None and lconv.policy.core is not None:
        core = lconv.policy.core
    if core is None:
        core = next((r.policy.core for r in reads if r.policy.core is not None), None)
    if core is not None and core.co_insurance is None:
        # co-insurance is case-wide (as P7): a share table printed on another policy document of the case
        ci = next((r.policy.core.co_insurance for r in reads if r.policy.core is not None
                   and r.policy.core.co_insurance is not None), None)
        core.co_insurance = ci if ci is not None else (lconv.policy.core.co_insurance if lconv is not None and
                                                        lconv.policy.core is not None else None)
    program = next((r.policy.program_family for r in reads if O.is_known(r.policy.program_family)), None)
    if program is None and lconv is not None and O.is_known(lconv.policy.program_family):
        program = lconv.policy.program_family
    if program is None:
        program = reads[0].policy.program_family if reads else (lconv.policy.program_family if lconv is not None
                                                                  else O.UnknownTerm("unknown"))
    # the reader's references: resolved only against a provision of THIS case that prints its wording
    for ref in reader_refs:
        tgt = [x.pid for x in provisions if x.wording_status == "present" and x.wording and
               ((x.code and _nt(x.code) in _nt(ref.text)) or (_nt(x.title) and _nt(x.title) in _nt(ref.text)))]
        if len(tgt) == 1:
            ref.resolution_status, ref.target_id = "resolved", tgt[0]
        elif len(tgt) > 1:
            ref.resolution_status, ref.candidates, ref.reason_code = "ambiguous", tgt, "REFERENCE_AMBIGUOUS"
        else:
            ref.resolution_status, ref.reason_code = "missing", "REFERENCE_UNRESOLVED"
    references: List[M.Reference] = list(reader_refs)
    # P4 over the page text of every policy document in the model — ONCE — mapped onto the grounded values
    layouts: List[LY.LayoutDocument] = []
    for r in reads:
        pg = pages.get(r.doc_id)
        if not pg:
            conv.limitations.append("NO_PAGE_TEXT: %s — no stored page text; its relations are not computed" % r.doc_id)
            continue
        want = (docs.get(r.doc_id) or {}).get("src_hash")
        if want and _text_hash(pg) != want:
            conv.limitations.append("P8_PAGE_TEXT_CHANGED: %s — the stored page text is not the text the read grounded "
                                    "against; its relations are not computed (re-extract the case)" % r.doc_id)
            continue
        layouts.append(layout_for(r.doc_id, read_pages(pg)))
    for n in legacy:
        if pages.get(n):
            layouts.append(LY.parse_document(n, pages[n]))     # exactly the P7 converter's layout of it
    relations: List[M.Relation] = []
    state = None
    if layouts:
        facts = {d.doc_id: G._index(d).fs for d in layouts}
        g = RC.reconcile(layouts, facts)
        conv.graph = g
        fact_vid: Dict[str, str] = {}
        for v in values:
            if v.origin is None or v.origin.document_id not in facts:
                continue
            for f in facts[v.origin.document_id].facts:
                if f.quarantined or f.number is None or f.number.normalized is None or f.grounding.page != v.origin.page:
                    continue
                fq = G.compact(f.grounding.raw_quote or "")
                if v.amount is not None:
                    if float(f.number.normalized) != v.amount:
                        continue
                    if (v.origin.cell and f.grounding.cell_id == v.origin.cell) or (
                            not v.origin.cell and fq and fq in G.compact(v.origin.quote or "")):
                        fact_vid.setdefault(f.fact_id, v.vid)
                elif not v.origin.cell and fq and fq in G.compact(v.origin.quote or ""):
                    # a figure printed INSIDE a wording value (an excess clause's minimum ...) is that value's
                    fact_vid.setdefault(f.fact_id, v.vid)
        vals = {v.vid: v for v in values}
        unread = 0
        for rel in g.relations:
            s, t = fact_vid.get(rel.source), fact_vid.get(rel.target)
            if not s or not t or s == t:
                unread += s != t
                continue
            x = M.Relation.from_dict(rel.to_dict())
            x.source, x.target = s, t
            relations.append(x)
            if G.may_refine_to_si_component(rel, vals[s], vals[t]):
                vals[s].value_concept = "si_component"
                vals[s].derivation = M.DerivationInfo(method="rule", inputs=[rel.rid or rel.source, rel.target],
                                                      relation_ids=[rel.rid] if rel.rid else [], confidence="high",
                                                      reason_codes=["SI_COMPONENT"],
                                                      notes=["a strong component relation (P4) re-classified the "
                                                             "grounded value row as a component of its total"])
                row = (conv.rows.get(s) or {}).get("row")
                if isinstance(row, dict) and "value_kind" in row:
                    row["value_kind"] = _value_kind("si_component")
        named = {G.compact(x.text) for x in reader_refs}
        for ref in g.references:
            frm = fact_vid.get(ref.from_ or "")
            if not frm:
                # cited from text no read grounded: never part of the model — but a document / clause / memo the
                # policy points to and the case does not resolve is NAMED (once, and not beside the reader's own
                # record of the same reference), its wording never filled
                key = G.compact(ref.text)
                if ref.target_type != "value" and ref.resolution_status != "resolved" and key and \
                        not any(key in k or k in key for k in named if k):
                    named.add(key)
                    conv.limitations.append(
                        "UNLINKED_REFERENCE: '%s' (%s, %s) cited in %s by text no read grounded — its wording is not in "
                        "the model and is never filled" % (_ws(ref.text), ref.target_type, ref.resolution_status,
                                                            str(ref.from_ or "").split("#")[0] or "?"))
                continue
            x = M.Reference.from_dict(ref.to_dict())
            x.from_ = frm
            if x.target_id:
                tgt = fact_vid.get(x.target_id)
                if tgt:
                    x.target_id = tgt
                else:
                    x.candidates, x.target_id = [x.target_id], None
                    x.resolution_status, x.reason_code = "unresolved", "REFERENCE_UNRESOLVED"
            x.candidates = [fact_vid.get(c, c) for c in x.candidates]
            if x.resolution_status == "ambiguous" and len(x.candidates) < 2:
                x.resolution_status = "unresolved"
            references.append(x)
        if unread:
            conv.limitations.append("P4_UNLINKED_RELATIONS: %d P4 relation(s) connect a figure no read grounded — left "
                                    "out of the model, never guessed" % unread)
        state = ST.policy_state(g, layouts, facts, loss_date)
        rids = {x.rid for x in relations if x.rid}
        state.effects = [e for e in state.effects if e.relation_id in rids]
    tp = core.type_of_policy if core is not None else None
    conv.type_of_policy = tp if tp is not None and tp.origin.grounding in ("verified", "fuzzy") else (
        lconv.type_of_policy if lconv is not None else None)
    secs = list(sections.values())
    if O.is_known(program):
        level = "known_family" if all(O.is_known(s.family) for s in secs) else "known_family_unknown_section"
    else:
        level = "unknown_family_known_interest" if any(s.interest != "other" for s in secs) else "fully_unknown"
    pm = M.PolicyModel(program_family=program, recognition_level=level, documents=documents, sections=secs,
                       values=values, provisions=provisions, subjects=subjects, locations=locations,
                       relations=relations, references=references, state=state, core=core,
                       quarantine=quarantine, incomplete_units=incomplete)
    # The documentary excess inventory of every policy document in the model, located
    # deterministically in its page text: never a reader output, so an older native read
    # is never re-read (re-billed) to obtain it, and never a claim applicability.
    from backend.policy_engine.excess import candidates_for
    pm.policy_excess_candidates = candidates_for(repo, [r.doc_id for r in reads] + legacy, pages)
    try:
        conv.policy = M.PolicyModel.from_dict(json.loads(json.dumps(pm.to_dict())))
    except (M.ModelError, O.OntologyError) as e:
        raise AD.ConversionError("the native policy model is invalid: %s" % e)
    conv.stats["values"] = len(values)
    conv.stats["provisions"] = len(provisions)
    conv.stats["quarantined"] = len(quarantine)
    conv.stats["effects"] = [dict(e, document=r.doc_id) for r in reads for e in r.effects]
    return conv
